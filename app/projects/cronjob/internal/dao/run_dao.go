package dao

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"gorm.io/gorm"

	mg "github.com/grand-thief-cash/chaos/app/infra/go/application/components/postgresgorm"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/consts"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
)

type RunDao interface {
	// Embed component so registry builders can return a RunDao where core.Component is required
	core.Component
	CreateScheduled(ctx context.Context, run *model.TaskRun) error
	CreateSkipped(ctx context.Context, run *model.TaskRun, skipType bizConsts.RunStatus) error // new helper to directly create a skipped run
	TransitionToRunning(ctx context.Context, runID int64) (bool, error)
	MarkSuccess(ctx context.Context, runID int64, code int, body string) error
	MarkFailed(ctx context.Context, runID int64, errMsg string) error
	MarkCanceled(ctx context.Context, runID int64) error
	MarkSkipped(ctx context.Context, runID int64, skipType bizConsts.RunStatus) error
	MarkTimeout(ctx context.Context, runID int64, errMsg string) error
	MarkCallbackPending(ctx context.Context, runID int64) error
	MarkFailedTimeout(ctx context.Context, runID int64, errMsg string) error
	MarkCallbackFailed(ctx context.Context, runID int64, errMsg string) error
	MarkCallbackPendingWithDeadline(ctx context.Context, runID int64, deadline time.Time) error
	Get(ctx context.Context, id int64) (*model.TaskRun, error)
	ListByTask(ctx context.Context, taskID int64, limit int) ([]*model.TaskRun, error)
	ListActive(ctx context.Context, limit int) ([]*model.TaskRun, error) // list currently active/pending runs
	ListCallbackPendingExpired(ctx context.Context, limit int) ([]*model.TaskRun, error)
	CountPerTask(ctx context.Context, limit int) (map[int64]int, error)
	DeleteOlderThan(ctx context.Context, taskID int64, deadline time.Time) (int64, error)
	DeleteKeepRecent(ctx context.Context, taskID int64, keep int) (int64, error)
	DeleteByIDs(ctx context.Context, ids []int64) (int64, error)
	ListIDsOffset(ctx context.Context, taskID int64, offset, limit int) ([]int64, error)
	ListByTaskFiltered(ctx context.Context, taskID int64, statuses []bizConsts.RunStatus, from, to *time.Time, limit, offset int, timeField string) ([]*model.TaskRun, error)
	ListRecentFiltered(ctx context.Context, taskID int64, statuses []bizConsts.RunStatus, from, to *time.Time, limit, offset int, timeField string) ([]*model.TaskRun, error)
	CountStatusByTask(ctx context.Context, taskID int64) (map[bizConsts.RunStatus]int64, error)
	// NEW methods
	ListSyncRunningStuck(ctx context.Context, startBefore time.Time, updatedBefore time.Time, limit int) ([]*model.TaskRun, error)
	ListByIDs(ctx context.Context, ids []int64) ([]*model.TaskRun, error)
	// Persist outbound request snapshot (headers/body) for a run.
	UpdateRequestSnapshot(ctx context.Context, runID int64, headersJSON string, body string) error
	// Persist downstream response snapshot (code/body/error) for observability.
	UpdateResponseSnapshot(ctx context.Context, runID int64, code *int, body string, errMsg string) error
}

type runDaoImpl struct {
	db *gorm.DB
	*core.BaseComponent
	GormComp *mg.PostgresGormComponent `infra:"dep:postgres_gorm"`
	dsName   string                    // 数据源名称
}

func NewRunDao(dsName string) RunDao {
	return &runDaoImpl{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_DAO_RUN, consts.COMPONENT_LOGGING),
		dsName:        dsName,
	}
}

func (d *runDaoImpl) Start(ctx context.Context) error {
	if err := d.BaseComponent.Start(ctx); err != nil {
		return err
	}
	db, err := d.GormComp.GetDB(d.dsName)
	if err != nil {
		return fmt.Errorf("get gorm db %s failed: %w", d.dsName, err)
	}
	d.db = db
	return nil
}

func (d *runDaoImpl) Stop(ctx context.Context) error {
	return d.BaseComponent.Stop(ctx)
}

func (r *runDaoImpl) CreateScheduled(ctx context.Context, run *model.TaskRun) error {
	if run.Status == "" {
		run.Status = bizConsts.Scheduled
	}
	if run.Attempt == 0 {
		run.Attempt = 1
	}
	if strings.TrimSpace(run.RequestHeaders) == "" { // JSON column requires valid document
		run.RequestHeaders = bizConsts.DEFAULT_JSON_STR
	}
	return r.db.WithContext(ctx).Create(run).Error
}

// CreateSkipped creates a run directly in a skipped terminal state (e.g. CONCURRENT_SKIP/OVERLAP_SKIP/FAILURE_SKIP)
// avoiding the two-step CreateScheduled + MarkSkipped update. end_time is set to NOW().
func (r *runDaoImpl) CreateSkipped(ctx context.Context, run *model.TaskRun, skipType bizConsts.RunStatus) error {
	if run.Attempt == 0 {
		run.Attempt = 1
	}
	if strings.TrimSpace(run.RequestHeaders) == "" {
		run.RequestHeaders = bizConsts.DEFAULT_JSON_STR
	}
	now := time.Now()
	run.Status = skipType
	run.EndTime = &now
	return r.db.WithContext(ctx).Create(run).Error
}

func (r *runDaoImpl) TransitionToRunning(ctx context.Context, runID int64) (bool, error) {
	now := time.Now()
	res := r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status=?", runID, bizConsts.Scheduled).Updates(map[string]any{"status": bizConsts.Running, "start_time": &now})
	return res.RowsAffected == 1 && res.Error == nil, res.Error
}

func (r *runDaoImpl) MarkSuccess(ctx context.Context, runID int64, code int, body string) error {
	// Add status guard to avoid overwriting TIMEOUT/FAILED states set by scanner concurrently.
	now := time.Now()
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status IN ?", runID, []bizConsts.RunStatus{bizConsts.Running, bizConsts.CallbackPending}).Updates(map[string]any{"status": bizConsts.Success, "response_code": code, "response_body": body, "end_time": &now}).Error
}

func (r *runDaoImpl) MarkFailed(ctx context.Context, runID int64, errMsg string) error {
	now := time.Now()
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status IN ?", runID, []bizConsts.RunStatus{bizConsts.Running, bizConsts.Scheduled}).Updates(map[string]any{"status": bizConsts.Failed, "error_message": errMsg, "end_time": &now}).Error
}

func (r *runDaoImpl) MarkCanceled(ctx context.Context, runID int64) error {
	now := time.Now()
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status IN ?", runID, []bizConsts.RunStatus{bizConsts.Scheduled, bizConsts.Running, bizConsts.CallbackPending}).Updates(map[string]any{"status": bizConsts.Canceled, "end_time": &now, "control_state": gorm.Expr("CASE WHEN exec_type='LONGRUN' THEN 'STOPPED' ELSE control_state END")}).Error
}

func (r *runDaoImpl) MarkSkipped(ctx context.Context, runID int64, skipType bizConsts.RunStatus) error {
	now := time.Now()
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status=?", runID, bizConsts.Scheduled).Updates(map[string]any{"status": skipType, "end_time": &now}).Error
}

func (r *runDaoImpl) MarkTimeout(ctx context.Context, runID int64, errMsg string) error {
	now := time.Now()
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status IN ?", runID, []bizConsts.RunStatus{bizConsts.Running, bizConsts.Scheduled}).Updates(map[string]any{"status": bizConsts.Timeout, "error_message": errMsg, "end_time": &now}).Error
}

func (r *runDaoImpl) MarkCallbackPending(ctx context.Context, runID int64) error {
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status IN ?", runID, []bizConsts.RunStatus{bizConsts.Running, bizConsts.Scheduled}).Updates(map[string]any{"status": bizConsts.CallbackPending, "callback_deadline": time.Now().Add(5 * time.Minute)}).Error
}

func (r *runDaoImpl) MarkFailedTimeout(ctx context.Context, runID int64, errMsg string) error {
	now := time.Now()
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status=?", runID, bizConsts.CallbackPending).Updates(map[string]any{"status": bizConsts.FailedTimeout, "error_message": errMsg, "end_time": &now}).Error
}

func (r *runDaoImpl) MarkCallbackFailed(ctx context.Context, runID int64, errMsg string) error {
	now := time.Now()
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status=?", runID, bizConsts.CallbackPending).Updates(map[string]any{"status": bizConsts.CallbackFailed, "error_message": errMsg, "end_time": &now}).Error
}

func (r *runDaoImpl) MarkCallbackPendingWithDeadline(ctx context.Context, runID int64, deadline time.Time) error {
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND status IN ?", runID, []bizConsts.RunStatus{bizConsts.Running, bizConsts.Scheduled}).Updates(map[string]any{"status": bizConsts.CallbackPending, "callback_deadline": deadline}).Error
}

func (r *runDaoImpl) Get(ctx context.Context, id int64) (*model.TaskRun, error) {
	var run model.TaskRun
	if err := r.db.WithContext(ctx).Where("id=?", id).First(&run).Error; err != nil {
		return nil, err
	}
	return &run, nil
}

func (r *runDaoImpl) ListByTask(ctx context.Context, taskID int64, limit int) ([]*model.TaskRun, error) {
	var list []*model.TaskRun
	q := r.db.WithContext(ctx).Where("task_id=?", taskID).Order("id DESC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if err := q.Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

func (r *runDaoImpl) ListActive(ctx context.Context, limit int) ([]*model.TaskRun, error) {
	var list []*model.TaskRun
	q := r.db.WithContext(ctx).Where("status IN ?", []bizConsts.RunStatus{bizConsts.Scheduled, bizConsts.Running, bizConsts.CallbackPending}).Order("id DESC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if err := q.Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

func (r *runDaoImpl) ListCallbackPendingExpired(ctx context.Context, limit int) ([]*model.TaskRun, error) {
	var list []*model.TaskRun
	q := r.db.WithContext(ctx).Where("status=? AND callback_deadline IS NOT NULL AND callback_deadline < NOW()", bizConsts.CallbackPending).Order("id ASC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if err := q.Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

// NEW: list RUNNING sync runs whose start_time & updated_at are older than thresholds (potentially stuck)
func (r *runDaoImpl) ListSyncRunningStuck(ctx context.Context, startBefore time.Time, updatedBefore time.Time, limit int) ([]*model.TaskRun, error) {
	var list []*model.TaskRun
	// join tasks to filter exec_type = SYNC
	q := r.db.WithContext(ctx).Model(&model.TaskRun{}).
		Joins("JOIN tasks ON tasks.id = task_runs.task_id").
		Where("task_runs.status = ?", bizConsts.Running).
		Where("tasks.exec_type = ?", bizConsts.ExecTypeSync).
		Where("task_runs.start_time IS NOT NULL AND task_runs.start_time < ?", startBefore).
		Where("task_runs.updated_at < ?", updatedBefore).
		Order("task_runs.id ASC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if err := q.Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

// NEW: bulk fetch runs by IDs
func (r *runDaoImpl) ListByIDs(ctx context.Context, ids []int64) ([]*model.TaskRun, error) {
	if len(ids) == 0 {
		return []*model.TaskRun{}, nil
	}
	var list []*model.TaskRun
	if err := r.db.WithContext(ctx).Where("id IN ?", ids).Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

func (r *runDaoImpl) UpdateRequestSnapshot(ctx context.Context, runID int64, headersJSON string, body string) error {
	if strings.TrimSpace(headersJSON) == "" { // JSON column requires valid document
		headersJSON = bizConsts.DEFAULT_JSON_STR
	} else {
		// validate JSON to avoid DB error; fallback to empty object
		var tmp any
		if err := json.Unmarshal([]byte(headersJSON), &tmp); err != nil {
			headersJSON = bizConsts.DEFAULT_JSON_STR
		}
	}
	// Request snapshot is immutable once built; no status guard needed.
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).
		Where("id=?", runID).
		Updates(map[string]any{"request_headers": headersJSON, "request_body": body}).Error
}

func (r *runDaoImpl) UpdateResponseSnapshot(ctx context.Context, runID int64, code *int, body string, errMsg string) error {
	updates := map[string]any{"response_body": body}
	if code != nil {
		updates["response_code"] = *code
	}
	if strings.TrimSpace(errMsg) != "" {
		updates["error_message"] = errMsg
	}
	return r.db.WithContext(ctx).Model(&model.TaskRun{}).
		Where("id=?", runID).
		Updates(updates).Error
}

func (r *runDaoImpl) CountPerTask(ctx context.Context, limit int) (map[int64]int, error) {
	rows, err := r.db.WithContext(ctx).Model(&model.TaskRun{}).Select("task_id, COUNT(*) as cnt").Group("task_id").Order("cnt DESC").Rows()
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	res := make(map[int64]int)
	for rows.Next() {
		var taskID int64
		var cnt int
		if err := rows.Scan(&taskID, &cnt); err != nil {
			return nil, err
		}
		res[taskID] = cnt
		if limit > 0 && len(res) >= limit {
			break
		}
	}
	return res, nil
}

func (r *runDaoImpl) DeleteOlderThan(ctx context.Context, taskID int64, deadline time.Time) (int64, error) {
	q := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Where("scheduled_time < ?", deadline)
	if taskID > 0 {
		q = q.Where("task_id=?", taskID)
	}
	res := q.Delete(&model.TaskRun{})
	return res.RowsAffected, res.Error
}

func (r *runDaoImpl) DeleteKeepRecent(ctx context.Context, taskID int64, keep int) (int64, error) {
	if keep <= 0 { // delete all for task or all tasks
		if taskID > 0 {
			res := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Where("task_id=?", taskID).Delete(&model.TaskRun{})
			return res.RowsAffected, res.Error
		}
		res := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Delete(&model.TaskRun{})
		return res.RowsAffected, res.Error
	}
	// delete older than top keep ids
	if taskID > 0 {
		var ids []int64
		if err := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Model(&model.TaskRun{}).Where("task_id=?", taskID).Order("id DESC").Offset(keep).Pluck("id", &ids).Error; err != nil {
			return 0, err
		}
		if len(ids) == 0 {
			return 0, nil
		}
		res := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Where("id IN ?", ids).Delete(&model.TaskRun{})
		return res.RowsAffected, res.Error
	}
	// global scenario: iterate tasks
	counts, err := r.CountPerTask(ctx, 0)
	if err != nil {
		return 0, err
	}
	var total int64
	for tid := range counts {
		var ids []int64
		if err := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Model(&model.TaskRun{}).Where("task_id=?", tid).Order("id DESC").Offset(keep).Pluck("id", &ids).Error; err != nil {
			continue
		}
		if len(ids) == 0 {
			time.Sleep(500 * time.Millisecond)
			continue
		}
		res := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Where("id IN ?", ids).Delete(&model.TaskRun{})
		total += res.RowsAffected
		time.Sleep(500 * time.Millisecond) // throttle to reduce DB pressure
	}
	return total, nil
}

func (r *runDaoImpl) DeleteByIDs(ctx context.Context, ids []int64) (int64, error) {
	res := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Where("id IN ?", ids).Delete(&model.TaskRun{})
	return res.RowsAffected, res.Error
}

func (r *runDaoImpl) ListIDsOffset(ctx context.Context, taskID int64, offset, limit int) ([]int64, error) {
	var ids []int64
	q := r.db.WithContext(ctx).Where("status NOT IN ?", longrunActive).Model(&model.TaskRun{}).Order("id DESC").Offset(offset)
	if taskID > 0 {
		q = q.Where("task_id=?", taskID)
	}
	if limit > 0 {
		q = q.Limit(limit)
	}
	if err := q.Pluck("id", &ids).Error; err != nil {
		return nil, err
	}
	return ids, nil
}

func resolveTimeField(tf string) string {
	switch strings.ToLower(tf) {
	case "start", "start_time":
		return "start_time"
	case "end", "end_time":
		return "end_time"
	default:
		return "scheduled_time"
	}
}

func (r *runDaoImpl) ListByTaskFiltered(ctx context.Context, taskID int64, statuses []bizConsts.RunStatus, from, to *time.Time, limit, offset int, timeField string) ([]*model.TaskRun, error) {
	var list []*model.TaskRun
	col := resolveTimeField(timeField)
	q := r.db.WithContext(ctx).Where("task_id=?", taskID)
	if len(statuses) > 0 {
		q = q.Where("status IN ?", statuses)
	}
	if from != nil {
		q = q.Where(col+" >= ?", *from)
	}
	if to != nil {
		q = q.Where(col+" <= ?", *to)
	}
	q = q.Order("id DESC")
	if offset > 0 {
		q = q.Offset(offset)
	}
	if limit > 0 {
		q = q.Limit(limit)
	}
	if err := q.Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

// ListRecentFiltered lists runs for the "recent runs" view. taskID<=0 means no
// task filter; empty statuses means all statuses (finished runs stay visible);
// time filters apply to the resolved time column (start_time by default from
// the controller).
func (r *runDaoImpl) ListRecentFiltered(ctx context.Context, taskID int64, statuses []bizConsts.RunStatus, from, to *time.Time, limit, offset int, timeField string) ([]*model.TaskRun, error) {
	var list []*model.TaskRun
	col := resolveTimeField(timeField)
	q := r.db.WithContext(ctx).Model(&model.TaskRun{})
	if taskID > 0 {
		q = q.Where("task_id = ?", taskID)
	}
	if len(statuses) > 0 {
		q = q.Where("status IN ?", statuses)
	}
	if from != nil {
		if timeField == "recent_default" {
			q = q.Where("(start_time >= ? OR (exec_type = ? AND status IN ?))", *from, bizConsts.ExecTypeLongRun, longrunActive)
		} else {
			q = q.Where(col+" >= ?", *from)
		}
	}
	if to != nil {
		q = q.Where(col+" <= ?", *to)
	}
	q = q.Order("id DESC")
	if offset > 0 {
		q = q.Offset(offset)
	}
	if limit > 0 {
		q = q.Limit(limit)
	}
	if err := q.Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

func (r *runDaoImpl) CountStatusByTask(ctx context.Context, taskID int64) (map[bizConsts.RunStatus]int64, error) {
	rows, err := r.db.WithContext(ctx).Model(&model.TaskRun{}).Select("status, COUNT(*) cnt").Where("task_id=?", taskID).Group("status").Rows()
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	res := make(map[bizConsts.RunStatus]int64)
	for rows.Next() {
		var status string
		var cnt int64
		if err := rows.Scan(&status, &cnt); err != nil {
			return nil, err
		}
		res[bizConsts.RunStatus(status)] = cnt
	}
	return res, nil
}
