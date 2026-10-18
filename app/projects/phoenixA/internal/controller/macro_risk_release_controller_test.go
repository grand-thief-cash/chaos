package controller

import (
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestReleaseEndpointRejectsMalformedInputBeforePersistence(t *testing.T) {
	c := &DomainObservationController{}
	for _, body := range []string{`[]`, `{}`, `[{"source":"unknown"}]`, `[{"source":"baidu","metric":"CPI_CORE_MOM_SA"}]`,
		`[{"source":"baidu","metric":"CPI_CORE_MOM_SA","scheduled_at":"2026-10-14T12:30:00Z"}] {}`} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/api/v2/macro-risk/releases/upsert", strings.NewReader(body))
		c.UpsertMacroRiskReleases(w, r)
		if w.Code != 400 {
			t.Fatalf("expected400, got %d: %s", w.Code, w.Body.String())
		}
	}
}

func TestReleaseQueryRejectsInvalidBoundsBeforeDatabaseAccess(t *testing.T) {
	c := &DomainObservationController{}
	for _, query := range []string{"start_date=wrong", "as_of=not-a-time", "limit=0", "limit=5001", "offset=-1",
		"as_of=" + time.Now().UTC().Add(time.Minute).Format(time.RFC3339Nano)} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("GET", "/api/v2/macro-risk/releases?"+query, nil)
		c.QueryMacroRiskReleases(w, r)
		if w.Code != 400 {
			t.Fatalf("expected400, got%d", w.Code)
		}
	}
}
