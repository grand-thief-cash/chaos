package dao

import (
	"context"
	"encoding/json"
	c "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
	"gorm.io/driver/postgres"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
	"os"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// The runner creates a disposable schema on a development database and applies
// the shipped migrations, so tests exercise actual PostgreSQL enum/index/JSONB semantics.
func TestLongRunPostgresLifecycle(t *testing.T) {
	dsn := os.Getenv("CRONJOB_TEST_DSN")
	if dsn == "" {
		t.Skip("requires disposable PostgreSQL schema via CRONJOB_TEST_DSN")
	}
	db, err := gorm.Open(postgres.Open(dsn), &gorm.Config{Logger: logger.Default.LogMode(logger.Silent)})
	if err != nil {
		t.Fatal(err)
	}
	sqlDB, _ := db.DB()
	defer sqlDB.Close()
	d := &runDaoImpl{db: db}
	ctx := context.Background()
	var taskID int64
	if err := db.Raw("INSERT INTO tasks(name,cron_expr,exec_type) VALUES ('longrun-integration','* * * * * *','LONGRUN') RETURNING id").Scan(&taskID).Error; err != nil {
		t.Fatal(err)
	}
	var created atomic.Int32
	var wg sync.WaitGroup
	ids := make(chan int64, 32)
	errs := make(chan error, 32)
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			row := &model.TaskRun{TaskID: taskID, ExecType: c.ExecTypeLongRun, Status: c.Scheduled, ScheduledTime: time.Now(), Attempt: 1}
			fresh, err := d.EnsureLongRun(ctx, row)
			if err != nil {
				errs <- err
				return
			}
			if fresh {
				created.Add(1)
			}
			ids <- row.ID
		}()
	}
	wg.Wait()
	close(ids)
	close(errs)
	for err := range errs {
		t.Error(err)
	}
	if t.Failed() {
		t.FailNow()
	}
	if created.Load() != 1 {
		t.Fatalf("concurrent dispatch created %d rows", created.Load())
	}
	var id int64
	for got := range ids {
		if id != 0 && id != got {
			t.Fatal("different identities")
		}
		id = got
	}
	if ok, err := d.TransitionToRunning(ctx, id); err != nil || !ok {
		t.Fatalf("start: %v %v", ok, err)
	}
	for i := 0; i < 3; i++ {
		row, err := d.HeartbeatLongRun(ctx, id, json.RawMessage(`{"cycles":3}`), "")
		if err != nil || row.ControlState != "RUNNING" {
			t.Fatalf("heartbeat: %v %v", row, err)
		}
	}
	var count int64
	db.Model(&model.TaskRun{}).Where("task_id=?", taskID).Count(&count)
	if count != 1 {
		t.Fatal("heartbeats created run rows")
	}
	if n, err := d.DeleteOlderThan(ctx, taskID, time.Now().Add(time.Hour)); n != 0 || err != nil {
		t.Fatalf("age cleanup deleted active: %d %v", n, err)
	}
	if n, err := d.DeleteKeepRecent(ctx, taskID, 0); n != 0 || err != nil {
		t.Fatalf("count cleanup deleted active: %d %v", n, err)
	}
	if n, err := d.DeleteByIDs(ctx, []int64{id}); n != 0 || err != nil {
		t.Fatalf("id cleanup deleted active: %d %v", n, err)
	}
	old := time.Now().Add(-96 * time.Hour)
	db.Model(&model.TaskRun{}).Where("id=?", id).Update("start_time", old)
	recent, err := d.ListRecentFiltered(ctx, taskID, nil, ptrTime(time.Now().Add(-72*time.Hour)), nil, 10, 0, "recent_default")
	if err != nil || len(recent) != 1 {
		t.Fatalf("old active longrun invisible: %v %v", recent, err)
	}
	explicit, err := d.ListRecentFiltered(ctx, taskID, nil, ptrTime(time.Now().Add(-72*time.Hour)), nil, 10, 0, "start_time")
	if err != nil || len(explicit) != 0 {
		t.Fatalf("explicit filter changed: %v %v", explicit, err)
	}
	// Simulate worker restart: recovery claims and returns the same ID.
	db.Exec("UPDATE task_runs SET heartbeat_at=now()-interval '10 minutes' WHERE id=?", id)
	db.Exec("ALTER TABLE task_runs DISABLE TRIGGER USER")
	db.Exec("UPDATE task_runs SET updated_at=now()-interval '10 minutes' WHERE id=?", id)
	db.Exec("ALTER TABLE task_runs ENABLE TRIGGER USER")
	recovered, err := d.RecoverLongRuns(ctx, 10)
	if err != nil || len(recovered) != 1 || recovered[0].ID != id {
		t.Fatalf("recovery: %v %v", recovered, err)
	}
	ok, err := d.ClaimLongRunRecovery(ctx, id)
	if err != nil || !ok {
		t.Fatalf("claim: %v %v", ok, err)
	}
	if ok, _ := d.ClaimLongRunRecovery(ctx, id); ok {
		t.Fatal("recovery claim was not exclusive")
	}
	db.Exec("UPDATE tasks SET status='DISABLED' WHERE id=?", taskID)
	row, err := d.HeartbeatLongRun(ctx, id, json.RawMessage(`{}`), "")
	if err != nil || row.ControlState != "STOP_REQUESTED" {
		t.Fatalf("stop: %v %v", row, err)
	}
	if err := d.MarkCanceled(ctx, id); err != nil {
		t.Fatal(err)
	}
	row, err = d.HeartbeatLongRun(ctx, id, json.RawMessage(`{}`), "")
	if err != nil || row.EndTime == nil || row.Status != c.Canceled {
		t.Fatal("terminal heartbeat resurrected run")
	}
	if n, err := d.DeleteByIDs(ctx, []int64{id}); n != 1 || err != nil {
		t.Fatalf("terminal cleanup: %d %v", n, err)
	}
}
func ptrTime(v time.Time) *time.Time { return &v }
