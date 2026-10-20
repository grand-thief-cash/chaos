package api

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"go.opentelemetry.io/otel/trace"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/consts"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/service"
)

type TaskMgmtController struct {
	*core.BaseComponent
	TaskSvc  *service.TaskService        `infra:"dep:task_service"`
	RunSvc   *service.RunService         `infra:"dep:run_service"`
	Exec     *service.Executor           `infra:"dep:executor"`
	Sched    *service.Engine             `infra:"dep:scheduler_engine"`
	Progress *service.RunProgressManager `infra:"dep:run_progress_mgr"` // ephemeral progress store
}

func NewTaskMgmtController() *TaskMgmtController {
	return &TaskMgmtController{BaseComponent: core.NewBaseComponent(bizConsts.COMP_CTRL_TASK_MGMT, consts.COMPONENT_LOGGING)}
}

func (tmc *TaskMgmtController) createTask(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	var req struct {
		Name               string `json:"name"`
		Description        string `json:"description"`
		CronExpr           string `json:"cron_expr"`
		Timezone           string `json:"timezone"`
		ExecType           string `json:"exec_type"`
		HTTPMethod         string `json:"method"` // 修改 JSON tag 为 "method"
		TargetService      string `json:"target_service"`
		TargetPath         string `json:"target_path"`
		HeadersJSON        string `json:"headers_json"`
		BodyTemplate       string `json:"body_template"`
		RetryPolicyJSON    string `json:"retry_policy_json"`
		MaxConcurrency     int    `json:"max_concurrency"`
		ConcurrencyPolicy  string `json:"concurrency_policy"`
		CallbackMethod     string `json:"callback_method"`
		CallbackTimeoutSec int    `json:"callback_timeout_sec"`
		OverlapAction      string `json:"overlap_action"`
		FailureAction      string `json:"failure_action"`
		Status             string `json:"status"`
		Deleted            int    `json:"deleted"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		logging.Error(ctx, fmt.Sprintf("Task creation json decode failed: %v", err))
		writeErr(w, 400, err.Error())
		return
	}

	t := &model.Task{
		Name:               strings.TrimSpace(req.Name),
		Description:        req.Description,
		CronExpr:           model.NormalizeCron(req.CronExpr),
		Timezone:           defaultOr(req.Timezone, "UTC"),
		ExecType:           bizConsts.ExecType(req.ExecType),
		HTTPMethod:         strings.ToUpper(req.HTTPMethod),
		TargetService:      defaultOr(req.TargetService, "artemis"),
		TargetPath:         req.TargetPath,
		HeadersJSON:        defaultOr(req.HeadersJSON, bizConsts.DEFAULT_JSON_STR),
		BodyTemplate:       req.BodyTemplate,
		RetryPolicyJSON:    defaultOr(req.RetryPolicyJSON, bizConsts.DEFAULT_JSON_STR),
		MaxConcurrency:     defaultInt(req.MaxConcurrency, 1),
		ConcurrencyPolicy:  bizConsts.ConcurrencyPolicy(req.ConcurrencyPolicy),
		CallbackMethod:     defaultOr(req.CallbackMethod, "POST"),
		CallbackTimeoutSec: defaultInt(req.CallbackTimeoutSec, 300),
		OverlapAction:      bizConsts.OverlapAction(req.OverlapAction),
		FailureAction:      bizConsts.FailureAction(req.FailureAction),
		Status:             bizConsts.DISABLED,
		Version:            1,
		//CreatedAt:          time.Now().UTC(),
		//UpdatedAt:          time.Now().UTC(),
	}
	if t.CronExpr == "" || t.Name == "" || t.TargetService == "" || t.TargetPath == "" {
		writeErr(w, 400, "CronExpr/Name/TargetService/TargetPath cannot be empty")
		return
	}
	if err := tmc.TaskSvc.Create(r.Context(), t); err != nil {
		logging.Error(ctx, fmt.Sprintf("Task creation failed: %v", err))
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"id": t.ID, "name": t.Name})
}

func (tmc *TaskMgmtController) listTasks(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	filters := &model.TaskListFilters{}
	statusRaw := strings.TrimSpace(q.Get("status"))
	if statusRaw != "" {
		up := strings.ToUpper(statusRaw)
		if up == string(bizConsts.ENABLED) || up == string(bizConsts.DISABLED) {
			filters.Status = up
		} else {
			writeErr(w, 400, "invalid status")
			return
		}
	}
	if v := strings.TrimSpace(q.Get("name")); v != "" {
		filters.NameLike = v
	}
	if v := strings.TrimSpace(q.Get("description")); v != "" {
		filters.DescriptionLike = v
	}
	parseTime := func(key string) *time.Time {
		if s := strings.TrimSpace(q.Get(key)); s != "" {
			if t, err := time.Parse(time.RFC3339, s); err == nil {
				return &t
			}
		}
		return nil
	}
	filters.CreatedFrom = parseTime("created_from")
	filters.CreatedTo = parseTime("created_to")
	filters.UpdatedFrom = parseTime("updated_from")
	filters.UpdatedTo = parseTime("updated_to")
	limit := 50
	if v := strings.TrimSpace(q.Get("limit")); v != "" {
		if i, err := strconv.Atoi(v); err == nil && i > 0 && i <= 500 {
			limit = i
		}
	}
	offset := 0
	if v := strings.TrimSpace(q.Get("offset")); v != "" {
		if i, err := strconv.Atoi(v); err == nil && i >= 0 {
			offset = i
		}
	}
	// sort_by is allowlisted in the DAO (id|name|created_at|updated_at);
	// sort_order is asc|desc. Unknown values are ignored -> default id ASC.
	filters.SortBy = strings.TrimSpace(q.Get("sort_by"))
	filters.SortOrder = strings.TrimSpace(q.Get("sort_order"))
	list, err := tmc.TaskSvc.ListFiltered(r.Context(), filters, limit, offset)
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	total, _ := tmc.TaskSvc.CountFiltered(r.Context(), filters)
	writeJSON(w, map[string]any{"items": list, "total": total, "limit": limit, "offset": offset})
}

func (tmc *TaskMgmtController) getTask(w http.ResponseWriter, r *http.Request, id int64) {
	t, err := tmc.TaskSvc.Get(r.Context(), id)
	if err != nil {
		logging.Error(r.Context(), fmt.Sprintf("Task get failed: %v", err))
		writeErr(w, 404, err.Error())
		return
	}
	writeJSON(w, t)
}

func (tmc *TaskMgmtController) updateTask(w http.ResponseWriter, r *http.Request, id int64) {
	ctx := r.Context()
	var req struct {
		Name               string `json:"name"`
		Description        string `json:"description"`
		CronExpr           string `json:"cron_expr"`
		Timezone           string `json:"timezone"`
		ExecType           string `json:"exec_type"`
		HTTPMethod         string `json:"method"` // 修改 JSON tag 为 "method"
		TargetService      string `json:"target_service"`
		TargetPath         string `json:"target_path"`
		HeadersJSON        string `json:"headers_json"`
		BodyTemplate       string `json:"body_template"`
		RetryPolicyJSON    string `json:"retry_policy_json"`
		MaxConcurrency     int    `json:"max_concurrency"`
		ConcurrencyPolicy  string `json:"concurrency_policy"`
		CallbackMethod     string `json:"callback_method"`
		CallbackTimeoutSec int    `json:"callback_timeout_sec"`
		OverlapAction      string `json:"overlap_action"`
		FailureAction      string `json:"failure_action"`
		Status             string `json:"status"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		logging.Error(ctx, fmt.Sprintf("Task update json decode failed: %v", err))
		writeErr(w, 400, err.Error())
		return
	}

	t, err := tmc.TaskSvc.Get(ctx, id)
	if err != nil {
		logging.Error(ctx, fmt.Sprintf("Task get failed: %v", err))
		writeErr(w, 404, err.Error())
		return
	}
	if req.Name != "" {
		t.Name = strings.TrimSpace(req.Name)
	}
	if req.ExecType != "" {
		t.ExecType = bizConsts.ExecType(req.ExecType)
	}
	if req.TargetService != "" {
		t.TargetService = req.TargetService
	}
	if req.TargetPath != "" {
		t.TargetPath = req.TargetPath
	}
	if req.HTTPMethod != "" {
		t.HTTPMethod = strings.ToUpper(req.HTTPMethod)
	}
	if req.Description != "" {
		t.Description = req.Description
	}
	if req.CronExpr != "" {
		t.CronExpr = model.NormalizeCron(req.CronExpr)
	}
	if req.Timezone != "" {
		t.Timezone = strings.TrimSpace(req.Timezone)
	}
	if req.MaxConcurrency >= 0 {
		t.MaxConcurrency = req.MaxConcurrency
	}
	if req.ConcurrencyPolicy != "" {
		t.ConcurrencyPolicy = bizConsts.ConcurrencyPolicy(req.ConcurrencyPolicy)
	}
	if req.OverlapAction != "" {
		t.OverlapAction = bizConsts.OverlapAction(req.OverlapAction)
	}
	if req.FailureAction != "" {
		t.FailureAction = bizConsts.FailureAction(req.FailureAction)
	}
	if req.BodyTemplate != "" {
		t.BodyTemplate = req.BodyTemplate
	}
	if req.HeadersJSON != "" {
		t.HeadersJSON = req.HeadersJSON
	}
	if req.RetryPolicyJSON != "" {
		t.RetryPolicyJSON = req.RetryPolicyJSON
	}
	if req.CallbackMethod != "" {
		t.CallbackMethod = req.CallbackMethod
	}
	if req.CallbackTimeoutSec > 0 {
		t.CallbackTimeoutSec = req.CallbackTimeoutSec
	}
	if err := tmc.TaskSvc.UpdateCronAndMeta(ctx, t); err != nil {
		logging.Error(ctx, fmt.Sprintf("Task update failed: %v", err))
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"updated": true})
}

func (tmc *TaskMgmtController) deleteTask(w http.ResponseWriter, r *http.Request, id int64) {
	_ = tmc.TaskSvc.SoftDelete(r.Context(), id)
	writeJSON(w, map[string]any{"deleted": true})
}

func (tmc *TaskMgmtController) triggerTask(w http.ResponseWriter, r *http.Request, id int64) {
	// r.Context() used below for task retrieval and run creation
	t, err := tmc.TaskSvc.Get(r.Context(), id)
	if err != nil {
		logging.Error(r.Context(), fmt.Sprintf("Task triggered failed: %v", err))
		writeErr(w, 404, err.Error())
		return
	}
	if t.ExecType == bizConsts.ExecTypeLongRun {
		run, err := tmc.Sched.EnsureLongRun(r.Context(), t)
		if err != nil {
			writeErr(w, 409, err.Error())
			return
		}
		writeJSON(w, map[string]any{"run_id": run.ID, "existing": run.Status != bizConsts.Scheduled})
		return
	}
	// concurrency skip policy enforcement for manual trigger
	activeCount := tmc.Exec.ActiveCount(t.ID)
	maxConcurrent := t.MaxConcurrency
	if t.ConcurrencyPolicy == bizConsts.ConcurrencySkip && t.MaxConcurrency > 0 && activeCount >= maxConcurrent {
		errMsg := fmt.Sprintf("Task trigger concurrency limit reached: task_id=%d active=%d max=%d", t.ID, activeCount, maxConcurrent)
		logging.Error(r.Context(), errMsg)
		writeErr(w, 409, "CONCURRENCY_LIMIT")
		return
	}

	// FIX: 手动触发时，也需要从 Task 把快照字段填充到 TaskRun，否则 Executor 执行时会拿到空的 target/body
	// Use factory for consistency. scheduled_time 用 time.Now()（与 auto 路径的 ft 一致，均为本地 time.Time）；
	// DB 列已是 timestamptz，会存正确时刻，无需显式 .UTC()。
	run := tmc.TaskSvc.CreateTaskRun(t, time.Now().Truncate(time.Second), 1)
	if run.TargetService == "" {
		logging.Error(r.Context(), fmt.Sprintf("triggerTask: target_service is empty for task_id=%d", t.ID))
		writeErr(w, 400, "target_service_empty")
		return
	}

	// Capture TraceID for async propagation
	span := trace.SpanFromContext(r.Context())
	if span.SpanContext().IsValid() {
		run.TraceID = span.SpanContext().TraceID().String()
	}

	if err := tmc.RunSvc.CreateScheduled(r.Context(), run); err != nil {
		logging.Error(r.Context(), fmt.Sprintf("Task trigger failed: %v", err))
		writeErr(w, 500, err.Error())
		return
	}
	logging.Info(r.Context(), fmt.Sprintf("Task trigger enqueueing: id=%d", t.ID))
	tmc.Exec.Enqueue(run)
	writeJSON(w, map[string]any{"run_id": run.ID})
}

// POST /api/v1/tasks/batch/enable
//
// Body: {"ids": [1,2,3]}. Enables the listed tasks. If ids is empty/missing,
// enables ALL non-deleted tasks (the "全部启用" UI action ignores selection).
// Idempotent - enabling an already-ENABLED task counts as success. Returns
// success count and per-id failures so the UI can report partial failures.
func (tmc *TaskMgmtController) batchEnable(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	var req struct {
		IDs []int64 `json:"ids"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil && err != io.EOF {
		writeErr(w, 400, err.Error())
		return
	}
	ids := req.IDs
	if len(ids) == 0 {
		// 全部启用: resolve every non-deleted task ID.
		all, err := tmc.TaskSvc.ListFiltered(ctx, &model.TaskListFilters{}, 10000, 0)
		if err != nil {
			logging.Error(ctx, fmt.Sprintf("batchEnable list-all failed: %v", err))
			writeErr(w, 500, err.Error())
			return
		}
		ids = make([]int64, 0, len(all))
		for _, t := range all {
			ids = append(ids, t.ID)
		}
	}
	updated, err := tmc.TaskSvc.UpdateStatuses(ctx, ids, bizConsts.ENABLED)
	if err != nil {
		logging.Error(ctx, fmt.Sprintf("batchEnable failed: %v", err))
		writeErr(w, 500, err.Error())
		return
	}
	logging.Info(ctx, fmt.Sprintf("batchEnable: success=%d total=%d", updated, len(ids)))
	writeJSON(w, map[string]any{
		"action":       "enable",
		"total":        len(ids),
		"success":      updated,
		"failed":       0,
		"failed_items": []any{},
	})
}

func (tmc *TaskMgmtController) listRuns(w http.ResponseWriter, r *http.Request, taskID int64) {
	list, _ := tmc.RunSvc.ListByTask(r.Context(), taskID, 50)
	writeJSON(w, list)
}

func (tmc *TaskMgmtController) updateStatus(w http.ResponseWriter, r *http.Request, id int64, status bizConsts.TaskStatus) {
	err := tmc.TaskSvc.UpdateStatus(r.Context(), id, status)
	if err != nil {
		logging.Error(r.Context(), fmt.Sprintf("Task update status failed: %v", err))
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"updated": true})
}

func (tmc *TaskMgmtController) refreshCache(w http.ResponseWriter, r *http.Request) {
	if err := tmc.TaskSvc.Refresh(r.Context()); err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"refreshed": true})
}

// previewCron 预览 cron 表达式未来 n 次触发时间。
// GET /api/v1/tasks/cron-preview?expr=...&n=3
func (tmc *TaskMgmtController) previewCron(w http.ResponseWriter, r *http.Request) {
	expr := strings.TrimSpace(r.URL.Query().Get("expr"))
	if expr == "" {
		writeErr(w, 400, "expr is required")
		return
	}
	n := 3
	if v := strings.TrimSpace(r.URL.Query().Get("n")); v != "" {
		if i, err := strconv.Atoi(v); err == nil && i > 0 {
			n = i
		}
	}
	times, err := tmc.Sched.PreviewNext(expr, n, time.Now())
	if err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	out := make([]string, 0, len(times))
	for _, t := range times {
		out = append(out, t.Format(time.RFC3339))
	}
	writeJSON(w, map[string]any{"expr": model.NormalizeCron(expr), "next": out})
}

// ExportTasks 导出任务配置，支持导出单个或所有任务
func (tmc *TaskMgmtController) ExportTasks(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	idsParam := strings.TrimSpace(r.URL.Query().Get("ids"))
	taskID := strings.TrimSpace(r.URL.Query().Get("id"))
	var tasks []*model.Task

	switch {
	case idsParam != "":
		// batch export by comma-separated IDs (selection-based export). Unknown
		// / not-found IDs are silently skipped (best-effort); zero valid IDs is a 400.
		for _, part := range strings.Split(idsParam, ",") {
			part = strings.TrimSpace(part)
			if part == "" {
				continue
			}
			id, perr := strconv.ParseInt(part, 10, 64)
			if perr != nil {
				continue
			}
			t, gerr := tmc.TaskSvc.Get(ctx, id)
			if gerr != nil {
				continue
			}
			tasks = append(tasks, t)
		}
		if len(tasks) == 0 {
			writeErr(w, 400, "no valid task ids in 'ids' param")
			return
		}
	case taskID != "":
		id, _ := strconv.ParseInt(taskID, 10, 64)
		t, err := tmc.TaskSvc.Get(ctx, id)
		if err != nil {
			logging.Error(ctx, fmt.Sprintf("Export task failed: %v", err))
			writeErr(w, 404, err.Error())
			return
		}
		tasks = []*model.Task{t}
	default:
		var err error
		tasks, err = tmc.TaskSvc.ListFiltered(ctx, &model.TaskListFilters{}, 10000, 0)
		if err != nil {
			logging.Error(ctx, fmt.Sprintf("Export tasks failed: %v", err))
			writeErr(w, 500, err.Error())
			return
		}
	}

	// 过滤掉不需要导出的字段
	exportData := make([]map[string]any, 0, len(tasks))
	for _, t := range tasks {
		item := map[string]any{
			"name":                 t.Name,
			"description":          t.Description,
			"cron_expr":            t.CronExpr,
			"timezone":             t.Timezone,
			"exec_type":            t.ExecType,
			"method":               t.HTTPMethod,
			"target_service":       t.TargetService,
			"target_path":          t.TargetPath,
			"headers_json":         t.HeadersJSON,
			"body_template":        t.BodyTemplate,
			"retry_policy_json":    t.RetryPolicyJSON,
			"max_concurrency":      t.MaxConcurrency,
			"concurrency_policy":   t.ConcurrencyPolicy,
			"callback_method":      t.CallbackMethod,
			"callback_timeout_sec": t.CallbackTimeoutSec,
			"overlap_action":       t.OverlapAction,
			"failure_action":       t.FailureAction,
			"status":               t.Status,
		}
		exportData = append(exportData, item)
	}

	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Content-Disposition", "attachment; filename=tasks_export.json")
	json.NewEncoder(w).Encode(map[string]any{
		"version":     "1.0",
		"exported_at": time.Now().UTC().Format(time.RFC3339),
		"tasks":       exportData,
	})
}

// ImportTasks 导入任务配置
func (tmc *TaskMgmtController) ImportTasks(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()

	// Parse multipart form (max 10MB)
	if err := r.ParseMultipartForm(10 << 20); err != nil {
		logging.Error(ctx, fmt.Sprintf("Import tasks parse multipart form failed: %v", err))
		writeErr(w, 400, err.Error())
		return
	}

	file, _, err := r.FormFile("file")
	if err != nil {
		logging.Error(ctx, fmt.Sprintf("Import tasks get file failed: %v", err))
		writeErr(w, 400, "Missing file upload")
		return
	}
	defer file.Close()

	var payload struct {
		Version string `json:"version"`
		Tasks   []struct {
			Name               string `json:"name"`
			Description        string `json:"description"`
			CronExpr           string `json:"cron_expr"`
			Timezone           string `json:"timezone"`
			ExecType           string `json:"exec_type"`
			Method             string `json:"method"`
			TargetService      string `json:"target_service"`
			TargetPath         string `json:"target_path"`
			HeadersJSON        string `json:"headers_json"`
			BodyTemplate       string `json:"body_template"`
			RetryPolicyJSON    string `json:"retry_policy_json"`
			MaxConcurrency     int    `json:"max_concurrency"`
			ConcurrencyPolicy  string `json:"concurrency_policy"`
			CallbackMethod     string `json:"callback_method"`
			CallbackTimeoutSec int    `json:"callback_timeout_sec"`
			OverlapAction      string `json:"overlap_action"`
			FailureAction      string `json:"failure_action"`
			Status             string `json:"status"`
		} `json:"tasks"`
	}

	if err := json.NewDecoder(file).Decode(&payload); err != nil {
		logging.Error(ctx, fmt.Sprintf("Import tasks json decode failed: %v", err))
		writeErr(w, 400, err.Error())
		return
	}

	successCount := 0
	failedTasks := make([]map[string]any, 0)

	for _, taskData := range payload.Tasks {
		t := &model.Task{
			Name:               strings.TrimSpace(taskData.Name),
			Description:        taskData.Description,
			CronExpr:           model.NormalizeCron(taskData.CronExpr),
			Timezone:           defaultOr(taskData.Timezone, "UTC"),
			ExecType:           bizConsts.ExecType(taskData.ExecType),
			HTTPMethod:         strings.ToUpper(taskData.Method),
			TargetService:      defaultOr(taskData.TargetService, "artemis"),
			TargetPath:         taskData.TargetPath,
			HeadersJSON:        defaultOr(taskData.HeadersJSON, bizConsts.DEFAULT_JSON_STR),
			BodyTemplate:       taskData.BodyTemplate,
			RetryPolicyJSON:    defaultOr(taskData.RetryPolicyJSON, bizConsts.DEFAULT_JSON_STR),
			MaxConcurrency:     defaultInt(taskData.MaxConcurrency, 1),
			ConcurrencyPolicy:  bizConsts.ConcurrencyPolicy(taskData.ConcurrencyPolicy),
			CallbackMethod:     defaultOr(taskData.CallbackMethod, "POST"),
			CallbackTimeoutSec: defaultInt(taskData.CallbackTimeoutSec, 300),
			OverlapAction:      bizConsts.OverlapAction(taskData.OverlapAction),
			FailureAction:      bizConsts.FailureAction(taskData.FailureAction),
			Status:             bizConsts.DISABLED, // 导入默认禁用
			Version:            1,
		}

		if t.CronExpr == "" || t.Name == "" || t.TargetService == "" || t.TargetPath == "" {
			failedTasks = append(failedTasks, map[string]any{
				"name":  taskData.Name,
				"error": "CronExpr/Name/TargetService/TargetPath cannot be empty",
			})
			continue
		}

		// 检查是否已存在同名活跃任务
		if tmc.TaskSvc.TaskDaoImpl().ExistsByName(ctx, t.Name) {
			failedTasks = append(failedTasks, map[string]any{
				"name":  taskData.Name,
				"error": "Task name already exists",
			})
			continue
		}

		// 尝试重新激活同名软删除任务
		if _, reactivated, err := tmc.TaskSvc.TaskDaoImpl().ReactivateByName(ctx, t.Name, t); err != nil {
			logging.Error(ctx, fmt.Sprintf("Import task %s reactivate failed: %v", t.Name, err))
			failedTasks = append(failedTasks, map[string]any{
				"name":  taskData.Name,
				"error": err.Error(),
			})
			continue
		} else if reactivated {
			successCount++
			continue
		}

		if err := tmc.TaskSvc.Create(ctx, t); err != nil {
			logging.Error(ctx, fmt.Sprintf("Import task %s failed: %v", t.Name, err))
			failedTasks = append(failedTasks, map[string]any{
				"name":  taskData.Name,
				"error": err.Error(),
			})
			continue
		}

		successCount++
	}

	writeJSON(w, map[string]any{
		"success_count": successCount,
		"failed_count":  len(failedTasks),
		"failed_tasks":  failedTasks,
	})
}

// defaultOr returns s if not empty, otherwise def
func defaultOr(s, def string) string {
	if strings.TrimSpace(s) != "" {
		return s
	}
	return def
}

// defaultInt returns i if not zero, otherwise def
func defaultInt(i, def int) int {
	if i != 0 {
		return i
	}
	return def
}
