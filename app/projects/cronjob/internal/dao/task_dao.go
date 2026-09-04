package dao

import (
	"context"
	"fmt"
	"strings"
	"time"

	"gorm.io/gorm"
	"gorm.io/gorm/clause"

	mg "github.com/grand-thief-cash/chaos/app/infra/go/application/components/postgresgorm"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/consts"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
)

type TaskDao interface {
	Create(ctx context.Context, t *model.Task) error
	Get(ctx context.Context, id int64) (*model.Task, error)
	ListEnabled(ctx context.Context) ([]*model.Task, error)
	UpdateCronAndMeta(ctx context.Context, t *model.Task) error
	UpdateStatus(ctx context.Context, id int64, status bizConsts.TaskStatus) error
	UpdateStatuses(ctx context.Context, ids []int64, status bizConsts.TaskStatus) (int64, error)
	SoftDelete(ctx context.Context, id int64) error
	ExistsByName(ctx context.Context, name string) bool
	ReactivateByName(ctx context.Context, name string, t *model.Task) (int64, bool, error)
	// ListFiltered allows querying tasks by multiple optional filters.
	ListFiltered(ctx context.Context, f *model.TaskListFilters, limit, offset int) ([]*model.Task, error)
	CountFiltered(ctx context.Context, f *model.TaskListFilters) (int64, error)
	CreateTaskGroup(ctx context.Context, name string, taskIDs []int64) (*model.TaskGroup, error)
	ListTaskGroups(ctx context.Context) ([]*model.TaskGroup, error)
	GetTaskGroup(ctx context.Context, id int64) (*model.TaskGroup, error)
	DeleteTaskGroup(ctx context.Context, id int64) error
}

type TaskDaoImpl struct {
	*core.BaseComponent
	GormComp *mg.PostgresGormComponent `infra:"dep:postgres_gorm"`
	db       *gorm.DB
	dsName   string // 数据源名称（示例用 "main"）
}

// NewTaskDao now only needs dsName; mysql_gorm injected via tag.
func NewTaskDao(dsName string) *TaskDaoImpl {
	return &TaskDaoImpl{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_DAO_TASK, consts.COMPONENT_LOGGING),
		dsName:        dsName,
	}
}

// This start func is a implementation of BaseComponent's start method.
func (d *TaskDaoImpl) Start(ctx context.Context) error {
	// 标记 active（也可以先做依赖检查，再 SetActive）
	if err := d.BaseComponent.Start(ctx); err != nil {
		return err
	}
	// 到这里 mysql_gorm 已经被框架保证先启动（因为 Dependencies 中声明）
	db, err := d.GormComp.GetDB(d.dsName)
	if err != nil {
		return fmt.Errorf("get gorm db %s failed: %w", d.dsName, err)
	}
	d.db = db
	return nil
}

func (d *TaskDaoImpl) Stop(ctx context.Context) error {
	// 标记 inactive
	return d.BaseComponent.Stop(ctx)
}

func (d *TaskDaoImpl) Create(ctx context.Context, t *model.Task) error {
	if t.Version == 0 {
		t.Version = 1
	}
	if strings.TrimSpace(t.HeadersJSON) == "" {
		t.HeadersJSON = bizConsts.DEFAULT_JSON_STR
	}
	if strings.TrimSpace(t.RetryPolicyJSON) == "" {
		t.RetryPolicyJSON = bizConsts.DEFAULT_JSON_STR
	}
	if t.OverlapAction == "" {
		t.OverlapAction = bizConsts.DEFAULT_OVERLAP_ACTION
	}
	if t.FailureAction == "" {
		t.FailureAction = bizConsts.DEFAULT_FAILURE_ACTION
	}
	return d.db.WithContext(ctx).Create(t).Error
}

func (d *TaskDaoImpl) Get(ctx context.Context, id int64) (*model.Task, error) {
	var t model.Task
	if err := d.db.WithContext(ctx).Where("id=? AND deleted=0", id).First(&t).Error; err != nil {
		return nil, err
	}
	return &t, nil
}

func (d *TaskDaoImpl) ListEnabled(ctx context.Context) ([]*model.Task, error) {
	var list []*model.Task
	if err := d.db.WithContext(ctx).Where("status=? AND deleted=0", "ENABLED").Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

func (d *TaskDaoImpl) UpdateCronAndMeta(ctx context.Context, t *model.Task) error {
	updates := buildTaskUpdateMap(t)
	// optimistic lock with version
	res := d.db.WithContext(ctx).Model(&model.Task{}).
		Where("id=? AND version=? AND deleted=0", t.ID, t.Version).
		Clauses(clause.Locking{Strength: "UPDATE"}).
		Updates(updates)
	if res.Error != nil {
		return res.Error
	}
	if res.RowsAffected == 0 {
		return gorm.ErrRecordNotFound
	}
	// bump local struct version to reflect DB state
	t.Version++
	return nil
}

// buildTaskUpdateMap returns the column->value map persisted by UpdateCronAndMeta.
//
// Extracted to a pure function so it can be unit-tested without a DB: this is
// the exact spot where a field can be silently dropped from the UPDATE. The
// `name` column was once missing here, so editing a task's name in the UI had
// no effect (the controller set t.Name, but the UPDATE never wrote it). The
// test in task_dao_test.go guards against that class of regression - if you
// add a field to model.Task that the controller can mutate, add it here too.
func buildTaskUpdateMap(t *model.Task) map[string]interface{} {
	if strings.TrimSpace(t.HeadersJSON) == "" {
		t.HeadersJSON = bizConsts.DEFAULT_JSON_STR
	}
	if strings.TrimSpace(t.RetryPolicyJSON) == "" {
		t.RetryPolicyJSON = bizConsts.DEFAULT_JSON_STR
	}
	return map[string]interface{}{
		"name":                 t.Name,
		"description":          t.Description,
		"cron_expr":            t.CronExpr,
		"timezone":             t.Timezone,
		"exec_type":            t.ExecType,
		"http_method":          t.HTTPMethod,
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
		"version":              gorm.Expr("version + 1"),
	}
}

func (d *TaskDaoImpl) UpdateStatus(ctx context.Context, id int64, status bizConsts.TaskStatus) error {
	_, err := d.UpdateStatuses(ctx, []int64{id}, status)
	return err
}

func normalizeTaskIDs(ids []int64) ([]int64, error) {
	seen := make(map[int64]struct{}, len(ids))
	result := make([]int64, 0, len(ids))
	for _, id := range ids {
		if id <= 0 {
			return nil, fmt.Errorf("task id must be positive: %d", id)
		}
		if _, ok := seen[id]; ok {
			continue
		}
		seen[id] = struct{}{}
		result = append(result, id)
	}
	return result, nil
}

func (d *TaskDaoImpl) UpdateStatuses(ctx context.Context, ids []int64, status bizConsts.TaskStatus) (int64, error) {
	ids, err := normalizeTaskIDs(ids)
	if err != nil || len(ids) == 0 {
		return 0, err
	}
	var updated int64
	err = d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var count int64
		if err := tx.Model(&model.Task{}).
			Where("id IN ? AND deleted=0", ids).
			Count(&count).Error; err != nil {
			return err
		}
		if count != int64(len(ids)) {
			return fmt.Errorf(
				"one or more tasks do not exist or are deleted: requested=%d found=%d",
				len(ids), count,
			)
		}
		res := tx.Model(&model.Task{}).
			Where("id IN ? AND deleted=0", ids).
			Updates(map[string]any{
				"status":  status,
				"version": gorm.Expr("version + 1"),
			})
		if res.Error != nil {
			return res.Error
		}
		if res.RowsAffected != int64(len(ids)) {
			return fmt.Errorf(
				"task selection changed during status update: requested=%d updated=%d",
				len(ids), res.RowsAffected,
			)
		}
		updated = res.RowsAffected
		return nil
	})
	return updated, err
}

func (d *TaskDaoImpl) SoftDelete(ctx context.Context, id int64) error {
	return d.db.WithContext(ctx).Model(&model.Task{}).Where("id=?", id).Update("deleted", 1).Error
}

// taskSortColumns maps API sort_by keys to real column names. Allowlist-based
// to prevent SQL injection via ORDER BY - the column always comes from this
// map, never from raw user input; the direction is a fixed ASC/DESC literal.
var taskSortColumns = map[string]string{
	"id":         "id",
	"name":       "name",
	"created_at": "created_at",
	"updated_at": "updated_at",
}

func (d *TaskDaoImpl) ListFiltered(ctx context.Context, f *model.TaskListFilters, limit, offset int) ([]*model.Task, error) {
	var list []*model.Task
	db := d.db.WithContext(ctx).Model(&model.Task{}).Where("deleted=0")
	if f != nil {
		if f.Status != "" {
			db = db.Where("status=?", f.Status)
		}
		if f.NameLike != "" {
			like := fmt.Sprintf("%%%s%%", f.NameLike)
			db = db.Where("name LIKE ?", like)
		}
		if f.DescriptionLike != "" {
			like := fmt.Sprintf("%%%s%%", f.DescriptionLike)
			db = db.Where("description LIKE ?", like)
		}
		if f.CreatedFrom != nil {
			db = db.Where("created_at >= ?", f.CreatedFrom)
		}
		if f.CreatedTo != nil {
			db = db.Where("created_at <= ?", f.CreatedTo)
		}
		if f.UpdatedFrom != nil {
			db = db.Where("updated_at >= ?", f.UpdatedFrom)
		}
		if f.UpdatedTo != nil {
			db = db.Where("updated_at <= ?", f.UpdatedTo)
		}
	}
	if limit > 0 {
		db = db.Limit(limit)
	}
	if offset > 0 {
		db = db.Offset(offset)
	}
	// ORDER BY via allowlist (default id ASC, the previous hard-coded order was
	// id DESC - the UI now defaults to ascending and lets the user toggle).
	if err := db.Order(resolveTaskOrder(f)).Find(&list).Error; err != nil {
		return nil, err
	}
	return list, nil
}

// resolveTaskOrder turns the filter's SortBy/SortOrder into a safe "col DIR"
// ORDER BY fragment. The column always comes from the taskSortColumns
// allowlist (never raw user input) and the direction is a fixed ASC/DESC
// literal, so the result is safe to interpolate. Unknown SortBy falls back to
// id; SortOrder defaults to ASC and only "desc" (case-insensitive) yields DESC.
func resolveTaskOrder(f *model.TaskListFilters) string {
	orderCol := "id"
	if f != nil {
		if col, ok := taskSortColumns[f.SortBy]; ok {
			orderCol = col
		}
	}
	orderDir := "ASC"
	if f != nil && strings.EqualFold(f.SortOrder, "desc") {
		orderDir = "DESC"
	}
	return orderCol + " " + orderDir
}

func (d *TaskDaoImpl) CountFiltered(ctx context.Context, f *model.TaskListFilters) (int64, error) {
	var cnt int64
	db := d.db.WithContext(ctx).Model(&model.Task{}).Where("deleted=0")
	if f != nil {
		if f.Status != "" {
			db = db.Where("status=?", f.Status)
		}
		if f.NameLike != "" {
			like := fmt.Sprintf("%%%s%%", f.NameLike)
			db = db.Where("name LIKE ?", like)
		}
		if f.DescriptionLike != "" {
			like := fmt.Sprintf("%%%s%%", f.DescriptionLike)
			db = db.Where("description LIKE ?", like)
		}
		if f.CreatedFrom != nil {
			db = db.Where("created_at >= ?", f.CreatedFrom)
		}
		if f.CreatedTo != nil {
			db = db.Where("created_at <= ?", f.CreatedTo)
		}
		if f.UpdatedFrom != nil {
			db = db.Where("updated_at >= ?", f.UpdatedFrom)
		}
		if f.UpdatedTo != nil {
			db = db.Where("updated_at <= ?", f.UpdatedTo)
		}
	}
	if err := db.Count(&cnt).Error; err != nil {
		return 0, err
	}
	return cnt, nil
}

func (d *TaskDaoImpl) ExistsByName(ctx context.Context, name string) bool {
	var count int64
	d.db.WithContext(ctx).Model(&model.Task{}).Where("name=? AND deleted=0", name).Count(&count)
	return count > 0
}

// ReactivateByName finds a soft-deleted task by name and reactivates it with new field values.
// Returns (id, true) if reactivated, (0, false) if no soft-deleted record found.
func (d *TaskDaoImpl) ReactivateByName(ctx context.Context, name string, t *model.Task) (int64, bool, error) {
	var existing model.Task
	if err := d.db.WithContext(ctx).Unscoped().Where("name=? AND deleted=1", name).First(&existing).Error; err != nil {
		if err == gorm.ErrRecordNotFound {
			return 0, false, nil
		}
		return 0, false, err
	}

	updates := map[string]interface{}{
		"description":          t.Description,
		"cron_expr":            t.CronExpr,
		"timezone":             t.Timezone,
		"exec_type":            t.ExecType,
		"http_method":          t.HTTPMethod,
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
		"deleted":              0,
		"version":              gorm.Expr("version + 1"),
	}
	res := d.db.WithContext(ctx).Model(&model.Task{}).Where("id=? AND deleted=1", existing.ID).Updates(updates)
	if res.Error != nil {
		return 0, false, res.Error
	}
	existing.Version++
	t.ID = existing.ID
	t.Version = existing.Version
	return existing.ID, true, nil
}

func defaultTaskGroupName(now time.Time) string {
	return now.Format("20060102150405")
}

func (d *TaskDaoImpl) CreateTaskGroup(ctx context.Context, name string, taskIDs []int64) (*model.TaskGroup, error) {
	ids, err := normalizeTaskIDs(taskIDs)
	if err != nil {
		return nil, err
	}
	if len(ids) == 0 {
		return nil, fmt.Errorf("task_ids cannot be empty")
	}
	name = strings.TrimSpace(name)
	if name == "" {
		name = defaultTaskGroupName(time.Now())
	}
	group := &model.TaskGroup{Name: name}
	err = d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		var count int64
		if err := tx.Model(&model.Task{}).
			Where("id IN ? AND deleted=0", ids).
			Count(&count).Error; err != nil {
			return err
		}
		if count != int64(len(ids)) {
			return fmt.Errorf(
				"one or more tasks do not exist or are deleted: requested=%d found=%d",
				len(ids), count,
			)
		}
		if err := tx.Create(group).Error; err != nil {
			return err
		}
		items := make([]model.TaskGroupItem, 0, len(ids))
		for position, taskID := range ids {
			items = append(items, model.TaskGroupItem{
				GroupID:  group.ID,
				TaskID:   taskID,
				Position: position,
			})
		}
		return tx.Create(&items).Error
	})
	if err != nil {
		return nil, err
	}
	return d.GetTaskGroup(ctx, group.ID)
}

func loadTaskGroupTasks(db *gorm.DB, groupID int64) ([]*model.Task, error) {
	var tasks []*model.Task
	err := db.Table("tasks").
		Select("tasks.*").
		Joins("JOIN task_group_items ON task_group_items.task_id = tasks.id").
		Where("task_group_items.group_id = ?", groupID).
		Order("task_group_items.position ASC").
		Scan(&tasks).Error
	return tasks, err
}

func (d *TaskDaoImpl) GetTaskGroup(ctx context.Context, id int64) (*model.TaskGroup, error) {
	var group model.TaskGroup
	db := d.db.WithContext(ctx)
	if err := db.First(&group, "id = ?", id).Error; err != nil {
		return nil, err
	}
	tasks, err := loadTaskGroupTasks(db, group.ID)
	if err != nil {
		return nil, err
	}
	group.Tasks = tasks
	return &group, nil
}

func (d *TaskDaoImpl) ListTaskGroups(ctx context.Context) ([]*model.TaskGroup, error) {
	var groups []*model.TaskGroup
	db := d.db.WithContext(ctx)
	if err := db.Order("id DESC").Find(&groups).Error; err != nil {
		return nil, err
	}
	for _, group := range groups {
		tasks, err := loadTaskGroupTasks(db, group.ID)
		if err != nil {
			return nil, err
		}
		group.Tasks = tasks
	}
	return groups, nil
}

func (d *TaskDaoImpl) DeleteTaskGroup(ctx context.Context, id int64) error {
	return d.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		res := tx.Delete(&model.TaskGroup{}, "id = ?", id)
		if res.Error != nil {
			return res.Error
		}
		if res.RowsAffected == 0 {
			return gorm.ErrRecordNotFound
		}
		return nil
	})
}
