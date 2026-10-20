package dao

import (
	"context"
	"encoding/json"
	"errors"
	c "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
	"time"
)

// LongRunDao is optional for bounded-task callers and existing DAO test doubles.
type LongRunDao interface {
	EnsureLongRun(context.Context, *model.TaskRun) (bool, error)
	HeartbeatLongRun(context.Context, int64, json.RawMessage, string) (*model.TaskRun, error)
	StopLongRun(context.Context, int64) error
	StopTaskLongRuns(context.Context, []int64) error
	RecoverLongRuns(context.Context, int) ([]*model.TaskRun, error)
	ClaimLongRunRecovery(context.Context, int64) (bool, error)
}

var longrunActive = []c.RunStatus{c.Scheduled, c.Running, c.CallbackPending}

func (d *runDaoImpl) EnsureLongRun(ctx context.Context, run *model.TaskRun) (created bool, err error) {
	err = d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var task model.Task
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("id=? AND deleted=0", run.TaskID).Take(&task).Error; err != nil {
			return err
		}
		if task.Status != c.ENABLED || task.ExecType != c.ExecTypeLongRun {
			return errors.New("longrun_task_not_enabled")
		}
		var existing model.TaskRun
		err := tx.Where("task_id=? AND exec_type=? AND status IN ?", run.TaskID, c.ExecTypeLongRun, longrunActive).Order("id DESC").Take(&existing).Error
		if err == nil {
			*run = existing
			return nil
		}
		if !errors.Is(err, gorm.ErrRecordNotFound) {
			return err
		}
		var previous model.TaskRun
		err = tx.Where("task_id=? AND exec_type=?", run.TaskID, c.ExecTypeLongRun).Order("id DESC").Take(&previous).Error
		if err == nil && previous.EndTime != nil && previous.Status != c.Canceled && time.Since(*previous.EndTime) < 5*time.Minute {
			*run = previous
			return nil
		}
		if err != nil && !errors.Is(err, gorm.ErrRecordNotFound) {
			return err
		}
		run.ControlState = "STARTING"
		run.LongrunSnapshot = json.RawMessage(`{}`)
		if run.RequestHeaders == "" {
			run.RequestHeaders = "{}"
		}
		if err := tx.Create(run).Error; err != nil {
			return err
		}
		created = true
		return nil
	})
	return
}
func (d *runDaoImpl) HeartbeatLongRun(ctx context.Context, id int64, snapshot json.RawMessage, message string) (row *model.TaskRun, err error) {
	err = d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		row = &model.TaskRun{}
		if err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("id=? AND exec_type=?", id, c.ExecTypeLongRun).Take(row).Error; err != nil {
			return err
		}
		if row.EndTime != nil {
			return nil
		}
		var task model.Task
		if err := tx.Where("id=?", row.TaskID).Take(&task).Error; err != nil {
			return err
		}
		state := "RUNNING"
		if row.ControlState == "STOP_REQUESTED" || task.Status != c.ENABLED || task.Deleted != 0 {
			state = "STOP_REQUESTED"
		}
		now := time.Now()
		if len(snapshot) == 0 {
			snapshot = json.RawMessage(`{}`)
		}
		updates := map[string]any{"heartbeat_at": now, "updated_at": now, "control_state": state, "longrun_snapshot": snapshot, "error_message": message}
		if err := tx.Model(row).Updates(updates).Error; err != nil {
			return err
		}
		row.HeartbeatAt = &now
		row.ControlState = state
		row.LongrunSnapshot = snapshot
		return nil
	})
	return
}
func (d *runDaoImpl) StopLongRun(ctx context.Context, id int64) error {
	return d.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND exec_type=? AND status IN ?", id, c.ExecTypeLongRun, longrunActive).Updates(map[string]any{"control_state": "STOP_REQUESTED", "stop_requested_at": gorm.Expr("COALESCE(stop_requested_at,NOW())")}).Error
}
func (d *runDaoImpl) StopTaskLongRuns(ctx context.Context, ids []int64) error {
	if len(ids) == 0 {
		return nil
	}
	return d.db.WithContext(ctx).Model(&model.TaskRun{}).Where("task_id IN ? AND exec_type=? AND status IN ?", ids, c.ExecTypeLongRun, longrunActive).Updates(map[string]any{"control_state": "STOP_REQUESTED", "stop_requested_at": gorm.Expr("COALESCE(stop_requested_at,NOW())")}).Error
}
func (d *runDaoImpl) RecoverLongRuns(ctx context.Context, limit int) ([]*model.TaskRun, error) {
	var rows []*model.TaskRun
	err := d.db.WithContext(ctx).Where("exec_type=? AND status IN ?", c.ExecTypeLongRun, longrunActive).Where("control_state='STOP_REQUESTED' OR (updated_at<? AND (heartbeat_at IS NULL OR heartbeat_at<?))", time.Now().Add(-time.Minute), time.Now().Add(-5*time.Minute)).Order("id").Limit(limit).Find(&rows).Error
	return rows, err
}
func (d *runDaoImpl) ClaimLongRunRecovery(ctx context.Context, id int64) (bool, error) {
	now := time.Now()
	res := d.db.WithContext(ctx).Model(&model.TaskRun{}).Where("id=? AND exec_type=? AND status IN ? AND control_state<>'STOP_REQUESTED' AND updated_at<? AND (heartbeat_at IS NULL OR heartbeat_at<?)", id, c.ExecTypeLongRun, longrunActive, now.Add(-time.Minute), now.Add(-5*time.Minute)).Updates(map[string]any{"control_state": "LOST_HEARTBEAT", "updated_at": now})
	return res.RowsAffected == 1, res.Error
}
