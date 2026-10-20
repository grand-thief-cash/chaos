package service

import (
	"context"
	"encoding/json"
	c "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
	"io"
	"testing"
)

func TestLongRunRecoveryPreservesScopeIntervalAndCurrentCredentials(t *testing.T) {
	executor := NewExecutorDummyForLongrunTest()
	row := &model.TaskRun{ID: 71, TaskID: 8, ExecType: c.ExecTypeLongRun, Method: "POST", RequestHeaders: `{"Authorization":"***"}`, RequestBody: `{"scope":"rate_quotes","longrun":{"interval_seconds":900}}`}
	for attempt := 0; attempt < 4; attempt++ {
		req, err := executor.buildRequest(context.Background(), row, "http://example.invalid/tasks/run/US_RISK_REFRESH")
		if err != nil {
			t.Fatal(err)
		}
		if req.Header.Get("Authorization") != "Bearer current-test-token" {
			t.Fatal("masked credential replayed")
		}
		data, err := io.ReadAll(req.Body)
		if err != nil {
			t.Fatal(err)
		}
		req.Body.Close()
		var value struct {
			Body struct {
				Scope   string `json:"scope"`
				Longrun struct {
					Interval int `json:"interval_seconds"`
				} `json:"longrun"`
			} `json:"body"`
		}
		if err := json.Unmarshal(data, &value); err != nil {
			t.Fatal(err)
		}
		if value.Body.Scope != "rate_quotes" || value.Body.Longrun.Interval != 900 {
			t.Fatalf("attempt %d lost collector config: %s", attempt, data)
		}
		row.RequestBody = string(data)
	}
}
func NewExecutorDummyForLongrunTest() *Executor {
	return &Executor{TaskSvc: &TaskService{enabled: map[int64]*model.Task{8: {ID: 8, HeadersJSON: `{"Authorization":"Bearer current-test-token"}`}}}}
}
