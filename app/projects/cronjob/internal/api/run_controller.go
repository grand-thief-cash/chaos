package api

import (
	"encoding/json"
	"errors"
	"fmt"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/dao"
	"gorm.io/gorm"
	"net/http"
	"strings"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/service"

	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/api/runquery"
)

type RunMgmtController struct {
	*core.BaseComponent
	TaskSvc  *service.TaskService        `infra:"dep:task_service"`
	RunSvc   *service.RunService         `infra:"dep:run_service"`
	Exec     *service.Executor           `infra:"dep:executor"`
	Progress *service.RunProgressManager `infra:"dep:run_progress_mgr"`
	Cleanup  *service.RunCleanupService  `infra:"dep:run_cleanup"`
}

func NewRunMgmtController() *RunMgmtController {
	return &RunMgmtController{BaseComponent: core.NewBaseComponent(bizConsts.COMP_CTRL_RUN_MGMT)}
}

// listRunsByTask lists recent runs for a task (migrated from task controller)
func (c *RunMgmtController) listRunsByTask(w http.ResponseWriter, r *http.Request, taskID int64) {
	f := runquery.ParseFilters(r, 50)
	if len(f.Statuses) > 0 {
		if _, err := validateStatuses(f.Statuses); err != nil {
			writeErr(w, 400, err.Error())
			return
		}
	}
	list, err := c.RunSvc.ListByTaskFiltered(r.Context(), taskID, f.Statuses, f.From, f.To, f.Limit, f.Offset, f.TimeField)
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"items": list, "limit": f.Limit, "offset": f.Offset})
}

// listActiveRuns serves the "recent runs" view (GET /runs/active). With no
// filters it returns every run started in the last RecentRunsWindowHours
// (terminal runs stay visible instead of vanishing on completion); optional
// status / from / to / task_id / time_field / limit / offset query params
// narrow it exactly as requested.
func (c *RunMgmtController) listActiveRuns(w http.ResponseWriter, r *http.Request) {
	f := runquery.ParseFilters(r, 200)
	if len(f.Statuses) > 0 {
		if _, err := validateStatuses(f.Statuses); err != nil {
			writeErr(w, 400, err.Error())
			return
		}
	}
	taskID, err := runquery.ParseTaskIDFilter(r)
	if err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	from, timeField := runquery.ResolveRecentRunDefaults(f.From, f.To, f.TimeField, time.Now())
	if f.From == nil && f.To == nil {
		timeField = "recent_default"
	}
	list, err := c.RunSvc.ListRecentFiltered(r.Context(), taskID, f.Statuses, from, f.To, f.Limit, f.Offset, timeField)
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"items": list, "limit": f.Limit, "offset": f.Offset})
}

func (c *RunMgmtController) getRun(w http.ResponseWriter, r *http.Request, runID int64) {
	run, err := c.RunSvc.Get(r.Context(), runID)
	if err != nil {
		writeErr(w, 404, err.Error())
		return
	}
	writeJSON(w, run)
}

func (c *RunMgmtController) cancelRun(w http.ResponseWriter, r *http.Request, runID int64) {
	run, err := c.RunSvc.Get(r.Context(), runID)
	if err != nil {
		writeErr(w, 404, "run_not_found")
		return
	}
	if run.ExecType == bizConsts.ExecTypeLongRun {
		if run.EndTime != nil {
			writeJSON(w, map[string]any{"already_finalized": true})
			return
		}
		if err := c.TaskSvc.UpdateStatus(r.Context(), run.TaskID, bizConsts.DISABLED); err != nil {
			writeErr(w, 500, err.Error())
			return
		}
		go c.Exec.CancelRemote(run)
		writeJSON(w, map[string]any{"stop_requested": true})
		return
	}
	c.Exec.CancelRun(runID)
	// Also mark as canceled in DB for tasks not actively running (e.g., CallbackPending)
	_ = c.RunSvc.MarkCanceled(r.Context(), runID)
	// progress cleanup deferred to scanner (removed Clear)

	// Notify the target service (e.g. Artemis) so it can stop the running task.
	// Best-effort, async — do not block the cancel response.
	if run, err := c.RunSvc.Get(r.Context(), runID); err == nil && run.TargetService != "" {
		go c.Exec.CancelRemote(run)
	}

	writeJSON(w, map[string]any{"canceled": true})
}

func (c *RunMgmtController) getRunProgress(w http.ResponseWriter, r *http.Request, runID int64) {
	if c.Progress == nil {
		writeJSON(w, map[string]any{"run_id": runID, "percent": 0, "message": "progress_not_enabled"})
		return
	}
	p := c.Progress.Get(runID)
	if p == nil {
		writeJSON(w, map[string]any{"run_id": runID, "percent": 0, "message": "no_progress"})
		return
	}
	writeJSON(w, p)
}

func (c *RunMgmtController) setRunProgress(w http.ResponseWriter, r *http.Request, runID int64) {
	logging.Debug(r.Context(), fmt.Sprintf("Setting run progress for run: %d", runID))
	if c.Progress == nil {
		writeErr(w, 400, "progress_not_enabled")
		return
	}
	var req struct {
		Current int64  `json:"current"`
		Total   int64  `json:"total"`
		Message string `json:"message"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	if req.Total < 0 || req.Current < 0 {
		writeErr(w, 400, "negative_values_not_allowed")
		return
	}
	if req.Total == 0 && req.Current > 0 {
		writeErr(w, 400, "current_requires_total")
		return
	}
	run, err := c.RunSvc.Get(r.Context(), runID)
	if err != nil {
		writeErr(w, 404, "run_not_found")
		return
	}
	switch run.Status {
	case bizConsts.Scheduled, bizConsts.Running, bizConsts.CallbackPending:
	default:
		logging.Warn(r.Context(), fmt.Sprintf("Unknown run_status: %s", run.Status))
		writeErr(w, 400, "run_not_active")
		return
	}
	c.Progress.Set(runID, req.Current, req.Total, req.Message)
	writeJSON(w, map[string]any{"updated": true})
}

func (c *RunMgmtController) finalizeCallback(w http.ResponseWriter, r *http.Request, runID int64) {
	var req struct {
		Result string `json:"result"`
		Code   int    `json:"code"`
		Body   string `json:"body"`
		Error  string `json:"error_message"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	run, err := c.RunSvc.Get(r.Context(), runID)
	if err != nil {
		writeErr(w, 404, "run_not_found")
		return
	}
	if run.ExecType == bizConsts.ExecTypeLongRun {
		if run.EndTime != nil {
			writeJSON(w, map[string]any{"updated": false, "already_finalized": true})
			return
		}
		switch strings.ToLower(strings.TrimSpace(req.Result)) {
		case "success":
			if req.Code == 0 {
				req.Code = 200
			}
			err = c.RunSvc.MarkSuccess(r.Context(), runID, req.Code, req.Body)
		case "canceled":
			err = c.RunSvc.MarkCanceled(r.Context(), runID)
		case "failed":
			err = c.RunSvc.MarkFailed(r.Context(), runID, req.Error)
		default:
			writeErr(w, 400, "invalid_result")
			return
		}
		if err != nil {
			writeErr(w, 500, err.Error())
			return
		}
		writeJSON(w, map[string]any{"updated": true})
		return
	}
	if run.Status != bizConsts.CallbackPending {
		writeErr(w, 400, "run_not_in_callback_pending")
		return
	}
	// If the request payload is valid and accepted, we respond 200 even if internal processing fails.
	var svcErr error
	switch strings.ToLower(strings.TrimSpace(req.Result)) {
	case "success":
		if req.Code == 0 {
			req.Code = 200
		}
		svcErr = c.RunSvc.MarkSuccess(r.Context(), runID, req.Code, req.Body)
	case "failed_timeout":
		svcErr = c.RunSvc.MarkFailedTimeout(r.Context(), runID, defaultOr(req.Error, "callback_deadline_exceeded"))
	case "failed":
		svcErr = c.RunSvc.MarkCallbackFailed(r.Context(), runID, defaultOr(req.Error, "callback_failed"))
	default:
		writeErr(w, 400, "invalid_result")
		return
	}
	// progress cleanup deferred to scanner (removed Clear)
	if svcErr != nil {
		// Return 200 with an error payload to indicate the callback was accepted but internal processing failed
		writeJSON(w, map[string]any{"updated": false, "error": svcErr.Error()})
		return
	}
	writeJSON(w, map[string]any{"updated": true})
}

func (c *RunMgmtController) summaryRuns(w http.ResponseWriter, r *http.Request) {
	counts, err := c.Cleanup.Summary(r.Context(), 100000)
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	// gather terminal stats per task
	result := make(map[string]any)
	terminal := []bizConsts.RunStatus{bizConsts.Success, bizConsts.Failed, bizConsts.FailedTimeout, bizConsts.Canceled}
	// simple aggregate: total runs and terminal percentages per task
	aggregates := make(map[int64]map[string]any)
	for taskID, total := range counts {
		dist, _ := c.RunSvc.CountStatusByTask(r.Context(), taskID)
		aggregates[taskID] = map[string]any{"total_runs": total, "status_distribution": dist}
	}
	// remove approximate terminal ratio block or keep; we keep for now adding after dist
	// naive: re-query recent runs per task limited to e.g. 1000 to estimate terminal portion
	for taskID := range counts {
		list, _ := c.RunSvc.ListByTaskFiltered(r.Context(), taskID, nil, nil, nil, 1000, 0, "scheduled_time")
		var termCnt int
		for _, run := range list {
			for _, ts := range terminal {
				if run.Status == ts {
					termCnt++
					break
				}
			}
		}
		if len(list) > 0 {
			aggregates[taskID]["terminal_ratio_estimate"] = float64(termCnt) / float64(len(list))
		} else {
			aggregates[taskID]["terminal_ratio_estimate"] = 0.0
		}
	}
	result["counts"] = counts
	result["aggregates"] = aggregates
	writeJSON(w, result)
}

func (c *RunMgmtController) cleanupRuns(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Mode          string  `json:"mode"`
		TaskID        int64   `json:"task_id"`
		MaxAgeSeconds int64   `json:"max_age_seconds"`
		Keep          int     `json:"keep"`
		IDs           []int64 `json:"ids"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	mode := strings.ToLower(strings.TrimSpace(req.Mode))
	var deleted int64
	var err error
	switch mode {
	case "age":
		if req.MaxAgeSeconds <= 0 {
			writeErr(w, 400, "invalid_max_age_seconds")
			return
		}
		deleted, err = c.Cleanup.CleanupByAge(r.Context(), req.TaskID, time.Duration(req.MaxAgeSeconds)*time.Second)
	case "count":
		deleted, err = c.Cleanup.CleanupByKeep(r.Context(), req.TaskID, req.Keep)
	case "ids":
		deleted, err = c.Cleanup.CleanupByIDs(r.Context(), req.IDs)
	default:
		writeErr(w, 400, "invalid_mode")
		return
	}
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"deleted": deleted})
}

var allowedStatuses = map[bizConsts.RunStatus]struct{}{bizConsts.Scheduled: {}, bizConsts.Running: {}, bizConsts.Success: {}, bizConsts.Failed: {}, bizConsts.Timeout: {}, bizConsts.Retrying: {}, bizConsts.CallbackPending: {}, bizConsts.CallbackFailed: {}, bizConsts.FailedTimeout: {}, bizConsts.Canceled: {}, bizConsts.Skipped: {}, bizConsts.FailureSkip: {}, bizConsts.ConcurrentSkip: {}, bizConsts.OverlapSkip: {}}

// validate statuses; returns slice or error
func validateStatuses(list []bizConsts.RunStatus) ([]bizConsts.RunStatus, error) {
	for _, s := range list {
		if _, ok := allowedStatuses[s]; !ok {
			return nil, fmt.Errorf("invalid_status_%s", s)
		}
	}
	return list, nil
}

// Task runs stats endpoint
func (c *RunMgmtController) taskRunStats(w http.ResponseWriter, r *http.Request, taskID int64) {
	dist, err := c.RunSvc.CountStatusByTask(r.Context(), taskID)
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	var total int64
	for _, v := range dist {
		total += v
	}
	ratios := make(map[bizConsts.RunStatus]float64)
	if total > 0 {
		for k, v := range dist {
			ratios[k] = float64(v) / float64(total)
		}
	}
	// latency: average wait (start-scheduled) & exec (end-start)
	list, _ := c.RunSvc.ListByTaskFiltered(r.Context(), taskID, nil, nil, nil, 1000, 0, "scheduled_time")
	var sumWait, sumExec, waitSamples, execSamples int64
	for _, run := range list {
		if run.StartTime != nil && run.ScheduledTime.After(time.Time{}) {
			sumWait += run.StartTime.Sub(run.ScheduledTime).Milliseconds()
			waitSamples++
		}
		if run.StartTime != nil && run.EndTime != nil {
			sumExec += run.EndTime.Sub(*run.StartTime).Milliseconds()
			execSamples++
		}
	}
	avgWaitMs := int64(0)
	if waitSamples > 0 {
		avgWaitMs = sumWait / waitSamples
	}
	avgExecMs := int64(0)
	if execSamples > 0 {
		avgExecMs = sumExec / execSamples
	}
	writeJSON(w, map[string]any{"task_id": taskID, "total_runs": total, "status_distribution": dist, "status_ratios": ratios, "avg_wait_ms": avgWaitMs, "avg_exec_ms": avgExecMs, "sample_size": len(list)})
}

func (c *RunMgmtController) listAllRunProgress(w http.ResponseWriter, r *http.Request) {
	if c.Progress == nil {
		writeJSON(w, map[string]any{"items": []any{}, "enabled": false})
		return
	}
	list := c.Progress.List()
	writeJSON(w, map[string]any{"items": list, "enabled": true, "count": len(list)})
}

func (c *RunMgmtController) heartbeatLongRun(w http.ResponseWriter, r *http.Request, id int64) {
	var req struct {
		Snapshot json.RawMessage `json:"snapshot"`
		Message  string          `json:"message"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 16384)).Decode(&req); err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	if len(req.Message) > 1000 {
		req.Message = req.Message[:1000]
	}
	d, ok := c.RunSvc.RunDao.(dao.LongRunDao)
	if !ok {
		writeErr(w, 500, "longrun_unavailable")
		return
	}
	row, err := d.HeartbeatLongRun(r.Context(), id, req.Snapshot, req.Message)
	if err != nil {
		if errors.Is(err, gorm.ErrRecordNotFound) {
			writeErr(w, 409, "longrun_not_found")
		} else {
			// A temporary database failure must not look like an intentional stop.
			writeErr(w, 503, "heartbeat_temporarily_unavailable")
		}
		return
	}
	writeJSON(w, map[string]any{"run_id": id, "control_state": row.ControlState, "stop_requested": row.EndTime != nil || row.ControlState == "STOP_REQUESTED", "heartbeat_seconds": 60, "lease_seconds": 240})
}
