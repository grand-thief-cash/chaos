package service

import (
	"context"
	"fmt"
	"sync"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
)

// TaskService 负责 Task 的数据库访问 + 内存缓存（仅缓存 ENABLED 任务）
// 读操作（ListEnabled/GetEnabled）走内存；写操作成功后更新缓存。
// 并发安全：使用 RWMutex；ListEnabled 返回副本避免外部修改。
type TaskService struct {
	*core.BaseComponent
	TaskDao dao.TaskDao `infra:"dep:task_dao"`
	RunDao  dao.RunDao  `infra:"dep:run_dao"`

	mu      sync.RWMutex
	enabled map[int64]*model.Task // 缓存所有 ENABLED && 未删除 的任务
}

// TaskDaoImpl 提供对底层 DAO 的访问，用于控制器直接调用
func (s *TaskService) TaskDaoImpl() dao.TaskDao {
	return s.TaskDao
}

func NewTaskService() *TaskService {
	return &TaskService{BaseComponent: core.NewBaseComponent(bizConsts.COMP_SVC_TASK)}
}

func (s *TaskService) Start(ctx context.Context) error {
	if s.IsActive() {
		return nil
	}
	if err := s.BaseComponent.Start(ctx); err != nil {
		return err
	}
	list, err := s.TaskDao.ListEnabled(ctx)
	if err != nil {
		return err
	}
	s.mu.Lock()
	s.enabled = make(map[int64]*model.Task, len(list))
	for _, t := range list {
		s.enabled[t.ID] = t
	}
	s.mu.Unlock()
	logging.Info(ctx, fmt.Sprintf("task_service cache loaded count: %d", len(list)))
	return nil
}

func (s *TaskService) Stop(ctx context.Context) error {
	return s.BaseComponent.Stop(ctx)
}

// Create 创建任务并将 ENABLED 任务加入缓存
func (s *TaskService) Create(ctx context.Context, t *model.Task) error {
	if err := s.TaskDao.Create(ctx, t); err != nil {
		return err
	}
	if t.Status == bizConsts.ENABLED {
		s.mu.Lock()
		s.enabled[t.ID] = t
		s.mu.Unlock()
	}
	return nil
}

// Get 返回任务：若缓存中存在（仅 enabled）优先返回，否则查 DB。
func (s *TaskService) Get(ctx context.Context, id int64) (*model.Task, error) {
	s.mu.RLock()
	t, ok := s.enabled[id]
	s.mu.RUnlock()
	if ok {
		return t, nil
	}
	return s.TaskDao.Get(ctx, id)
}

// ListEnabled 从缓存返回所有 ENABLED 任务的副本
func (s *TaskService) ListEnabled(ctx context.Context) ([]*model.Task, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make([]*model.Task, 0, len(s.enabled))
	for _, t := range s.enabled {
		out = append(out, t)
	}
	return out, nil
}

// UpdateCronAndMeta 更新任务元数据（乐观锁），若任务仍处于 ENABLED 则更新缓存副本。
func (s *TaskService) UpdateCronAndMeta(ctx context.Context, t *model.Task) error {
	if err := s.TaskDao.UpdateCronAndMeta(ctx, t); err != nil {
		return err
	}
	if t.Status == bizConsts.ENABLED {
		s.mu.Lock()
		s.enabled[t.ID] = t
		s.mu.Unlock()
	}
	return nil
}

// UpdateStatus 更新任务状态并同步缓存。
func (s *TaskService) UpdateStatus(ctx context.Context, id int64, status bizConsts.TaskStatus) error {
	_, err := s.UpdateStatuses(ctx, []int64{id}, status)
	return err
}

// UpdateStatuses changes an exact selection in one DB transaction, then reloads
// the scheduler cache only after the transaction commits.
func (s *TaskService) UpdateStatuses(ctx context.Context, ids []int64, status bizConsts.TaskStatus) (int64, error) {
	updated, err := s.TaskDao.UpdateStatuses(ctx, ids, status)
	if err != nil {
		return 0, err
	}
	if status == bizConsts.DISABLED {
		if d, ok := s.RunDao.(dao.LongRunDao); ok {
			if err := d.StopTaskLongRuns(ctx, ids); err != nil {
				return updated, err
			}
		}
	}
	if updated == 0 {
		return 0, nil
	}
	if err := s.Refresh(ctx); err != nil {
		return updated, fmt.Errorf("statuses updated but cache refresh failed: %w", err)
	}
	return updated, nil
}

func (s *TaskService) CreateTaskGroup(ctx context.Context, name string, taskIDs []int64) (*model.TaskGroup, error) {
	return s.TaskDao.CreateTaskGroup(ctx, name, taskIDs)
}

func (s *TaskService) ListTaskGroups(ctx context.Context) ([]*model.TaskGroup, error) {
	return s.TaskDao.ListTaskGroups(ctx)
}

func (s *TaskService) GetTaskGroup(ctx context.Context, id int64) (*model.TaskGroup, error) {
	return s.TaskDao.GetTaskGroup(ctx, id)
}

func (s *TaskService) DeleteTaskGroup(ctx context.Context, id int64) error {
	return s.TaskDao.DeleteTaskGroup(ctx, id)
}

func (s *TaskService) UpdateTaskGroupStatus(ctx context.Context, id int64, status bizConsts.TaskStatus) (int64, error) {
	group, err := s.TaskDao.GetTaskGroup(ctx, id)
	if err != nil {
		return 0, err
	}
	ids := make([]int64, 0, len(group.Tasks))
	for _, task := range group.Tasks {
		if task != nil && task.Deleted == 0 {
			ids = append(ids, task.ID)
		}
	}
	return s.UpdateStatuses(ctx, ids, status)
}

// SoftDelete 软删除并移出缓存。
func (s *TaskService) SoftDelete(ctx context.Context, id int64) error {
	if err := s.TaskDao.SoftDelete(ctx, id); err != nil {
		return err
	}
	if d, ok := s.RunDao.(dao.LongRunDao); ok {
		if err := d.StopTaskLongRuns(ctx, []int64{id}); err != nil {
			return err
		}
	}
	s.mu.Lock()
	delete(s.enabled, id)
	s.mu.Unlock()
	return nil
}

// Refresh 强制全量重载（可用于运维手动调用）
func (s *TaskService) Refresh(ctx context.Context) error {
	list, err := s.TaskDao.ListEnabled(ctx)
	if err != nil {
		return err
	}
	s.mu.Lock()
	s.enabled = make(map[int64]*model.Task, len(list))
	for _, t := range list {
		s.enabled[t.ID] = t
	}
	s.mu.Unlock()
	return nil
}

func (s *TaskService) ListFiltered(ctx context.Context, f *model.TaskListFilters, limit, offset int) ([]*model.Task, error) {
	return s.TaskDao.ListFiltered(ctx, f, limit, offset)
}

func (s *TaskService) CountFiltered(ctx context.Context, f *model.TaskListFilters) (int64, error) {
	return s.TaskDao.CountFiltered(ctx, f)
}

// CreateTaskRun 从 Task 创建 TaskRun，统一初始化逻辑
func (s *TaskService) CreateTaskRun(task *model.Task, scheduledTime time.Time, attempt int) *model.TaskRun {
	return &model.TaskRun{
		TaskID:             task.ID,
		ScheduledTime:      scheduledTime,
		Status:             bizConsts.Scheduled,
		Attempt:            attempt,
		TargetService:      task.TargetService,
		TargetPath:         task.TargetPath,
		Method:             task.HTTPMethod,
		ExecType:           task.ExecType,
		CallbackTimeoutSec: task.CallbackTimeoutSec,
		RequestHeaders:     task.HeadersJSON,
		RequestBody:        task.BodyTemplate,
	}
}
