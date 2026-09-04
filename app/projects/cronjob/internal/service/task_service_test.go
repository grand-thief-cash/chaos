package service

import (
	"context"
	"fmt"
	"testing"

	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
)

// stubDao implements TaskDao for TaskService tests
type stubDao struct {
	tasks       map[int64]*model.Task
	groups      map[int64]*model.TaskGroup
	nextGroupID int64
}

func (s *stubDao) Create(ctx context.Context, t *model.Task) error        { s.tasks[t.ID] = t; return nil }
func (s *stubDao) Get(ctx context.Context, id int64) (*model.Task, error) { return s.tasks[id], nil }
func (s *stubDao) ListEnabled(ctx context.Context) ([]*model.Task, error) {
	var out []*model.Task
	for _, t := range s.tasks {
		if t.Status == bizConsts.ENABLED {
			out = append(out, t)
		}
	}
	return out, nil
}
func (s *stubDao) UpdateCronAndMeta(ctx context.Context, t *model.Task) error {
	s.tasks[t.ID] = t
	t.Version++
	return nil
}
func (s *stubDao) UpdateStatus(ctx context.Context, id int64, status bizConsts.TaskStatus) error {
	_, err := s.UpdateStatuses(ctx, []int64{id}, status)
	return err
}
func (s *stubDao) UpdateStatuses(ctx context.Context, ids []int64, status bizConsts.TaskStatus) (int64, error) {
	for _, id := range ids {
		if task := s.tasks[id]; task == nil || task.Deleted != 0 {
			return 0, fmt.Errorf("task %d not found", id)
		}
	}
	for _, id := range ids {
		if t := s.tasks[id]; t != nil {
			t.Status = status
			t.Version++
		}
	}
	return int64(len(ids)), nil
}
func (s *stubDao) SoftDelete(ctx context.Context, id int64) error {
	if t := s.tasks[id]; t != nil {
		t.Deleted = 1
	}
	return nil
}

// 以下方法为接口补全（stubDao 仅供 TaskService 缓存测试使用，简单实现即可）。
func (s *stubDao) ExistsByName(ctx context.Context, name string) bool {
	for _, t := range s.tasks {
		if t.Name == name && t.Deleted == 0 {
			return true
		}
	}
	return false
}
func (s *stubDao) ReactivateByName(ctx context.Context, name string, t *model.Task) (int64, bool, error) {
	for id, existing := range s.tasks {
		if existing.Name == name && existing.Deleted == 1 {
			existing.Deleted = 0
			return id, true, nil
		}
	}
	return 0, false, nil
}
func (s *stubDao) ListFiltered(ctx context.Context, f *model.TaskListFilters, limit, offset int) ([]*model.Task, error) {
	var out []*model.Task
	for _, t := range s.tasks {
		if t.Deleted == 0 {
			out = append(out, t)
		}
	}
	return out, nil
}
func (s *stubDao) CountFiltered(ctx context.Context, f *model.TaskListFilters) (int64, error) {
	rows, _ := s.ListFiltered(ctx, f, 0, 0)
	return int64(len(rows)), nil
}
func (s *stubDao) CreateTaskGroup(ctx context.Context, name string, taskIDs []int64) (*model.TaskGroup, error) {
	if s.groups == nil {
		s.groups = map[int64]*model.TaskGroup{}
	}
	s.nextGroupID++
	group := &model.TaskGroup{ID: s.nextGroupID, Name: name}
	for _, id := range taskIDs {
		if task := s.tasks[id]; task != nil && task.Deleted == 0 {
			group.Tasks = append(group.Tasks, task)
		} else {
			return nil, fmt.Errorf("task %d not found", id)
		}
	}
	s.groups[group.ID] = group
	return group, nil
}
func (s *stubDao) ListTaskGroups(ctx context.Context) ([]*model.TaskGroup, error) {
	groups := make([]*model.TaskGroup, 0, len(s.groups))
	for _, group := range s.groups {
		groups = append(groups, group)
	}
	return groups, nil
}
func (s *stubDao) GetTaskGroup(ctx context.Context, id int64) (*model.TaskGroup, error) {
	group := s.groups[id]
	if group == nil {
		return nil, fmt.Errorf("group %d not found", id)
	}
	return group, nil
}
func (s *stubDao) DeleteTaskGroup(ctx context.Context, id int64) error {
	delete(s.groups, id)
	return nil
}

func TestTaskServiceCacheLifecycle(t *testing.T) {
	da := &stubDao{tasks: map[int64]*model.Task{1: {ID: 1, Name: "t1", CronExpr: "* * * * * *", Status: bizConsts.ENABLED, Version: 1}, 2: {ID: 2, Name: "t2", CronExpr: "* * * * * *", Status: bizConsts.DISABLED, Version: 1}}}
	ts := NewTaskService()
	ts.TaskDao = da
	if err := ts.Start(context.Background()); err != nil {
		t.Fatalf("start failed: %v", err)
	}
	list, _ := ts.ListEnabled(context.Background())
	if len(list) != 1 {
		t.Fatalf("expected 1 enabled task, got %d", len(list))
	}
	// enable second
	if err := ts.UpdateStatus(context.Background(), 2, bizConsts.ENABLED); err != nil {
		t.Fatalf("update status failed: %v", err)
	}
	list, _ = ts.ListEnabled(context.Background())
	if len(list) != 2 {
		t.Fatalf("expected 2 enabled tasks, got %d", len(list))
	}
	// disable first
	if err := ts.UpdateStatus(context.Background(), 1, bizConsts.DISABLED); err != nil {
		t.Fatalf("update status failed: %v", err)
	}
	list, _ = ts.ListEnabled(context.Background())
	if len(list) != 1 {
		t.Fatalf("expected 1 enabled task after disable, got %d", len(list))
	}
}

func TestTaskServiceGroupStatusIsAtomicAndRefreshesCache(t *testing.T) {
	da := &stubDao{tasks: map[int64]*model.Task{
		1: {ID: 1, Name: "t1", Status: bizConsts.ENABLED, Version: 1},
		2: {ID: 2, Name: "t2", Status: bizConsts.ENABLED, Version: 1},
	}}
	ts := NewTaskService()
	ts.TaskDao = da
	if err := ts.Start(context.Background()); err != nil {
		t.Fatalf("start failed: %v", err)
	}
	group, err := ts.CreateTaskGroup(context.Background(), "deploy", []int64{1, 2})
	if err != nil {
		t.Fatalf("create group failed: %v", err)
	}
	updated, err := ts.UpdateTaskGroupStatus(
		context.Background(), group.ID, bizConsts.DISABLED,
	)
	if err != nil || updated != 2 {
		t.Fatalf("disable group updated=%d err=%v", updated, err)
	}
	if enabled, _ := ts.ListEnabled(context.Background()); len(enabled) != 0 {
		t.Fatalf("enabled cache has %d tasks after group disable", len(enabled))
	}

	// A missing member rejects the whole selection before any status changes.
	if _, err := ts.UpdateStatuses(
		context.Background(), []int64{1, 999}, bizConsts.ENABLED,
	); err == nil {
		t.Fatal("expected missing task to reject atomic batch")
	}
	if da.tasks[1].Status != bizConsts.DISABLED {
		t.Fatal("task 1 changed despite rejected atomic batch")
	}
}
