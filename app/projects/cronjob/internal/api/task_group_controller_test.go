package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestBatchDisableRejectsEmptySelection(t *testing.T) {
	controller := &TaskMgmtController{}
	req := httptest.NewRequest(
		http.MethodPost,
		"/api/v1/tasks/batch/disable",
		strings.NewReader(`{"ids":[]}`),
	)
	recorder := httptest.NewRecorder()

	controller.batchDisable(recorder, req)

	if recorder.Code != http.StatusBadRequest {
		t.Fatalf("expected status %d, got %d", http.StatusBadRequest, recorder.Code)
	}
	if !strings.Contains(recorder.Body.String(), "only operates on selected tasks") {
		t.Fatalf("unexpected response body: %s", recorder.Body.String())
	}
}
