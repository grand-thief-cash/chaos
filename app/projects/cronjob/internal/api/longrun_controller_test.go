package api

import (
	"context"
	"encoding/json"
	"errors"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/service"
	"gorm.io/gorm"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type heartbeatDAOStub struct {
	dao.RunDao
	dao.LongRunDao
	err error
}

func (d heartbeatDAOStub) HeartbeatLongRun(context.Context, int64, json.RawMessage, string) (*model.TaskRun, error) {
	return nil, d.err
}
func TestHeartbeatStorageFailureIsRetryableRatherThanStop(t *testing.T) {
	for _, tc := range []struct {
		err    error
		status int
	}{
		{errors.New("database temporarily unavailable"), http.StatusServiceUnavailable},
		{gorm.ErrRecordNotFound, http.StatusConflict},
	} {
		controller := &RunMgmtController{RunSvc: &service.RunService{RunDao: heartbeatDAOStub{err: tc.err}}}
		req := httptest.NewRequest(http.MethodPost, "/runs/1/heartbeat", strings.NewReader(`{"snapshot":{}}`))
		rec := httptest.NewRecorder()
		controller.heartbeatLongRun(rec, req, 1)
		if rec.Code != tc.status {
			t.Fatalf("got %d, want %d", rec.Code, tc.status)
		}
	}
}
