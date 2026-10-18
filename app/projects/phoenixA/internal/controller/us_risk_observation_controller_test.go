package controller

import (
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestUSRiskQueryInvalidBoundsNeverReachDatabase(t *testing.T) {
	c := &DomainObservationController{}
	for _, q := range []string{"", "metric=unknown", "metric=SPX&frequency=monthly", "metric=SPX&limit=0", "metric=SPX&offset=-1", "metric=SPX&start_date=wrong", "metric=SPX&as_of=" + time.Now().UTC().Add(time.Hour).Format(time.RFC3339Nano)} {
		w := httptest.NewRecorder()
		c.QueryUSRiskObservations(w, httptest.NewRequest("GET", "/api/v2/us-risk/observations?"+q, nil))
		if w.Code != 400 {
			t.Fatalf("query %s accepted", q)
		}
	}
	for _, body := range []string{`[]`, `{}`, `[{"metric":"SPX"}]`, `[] {}`} {
		w := httptest.NewRecorder()
		c.UpsertUSRiskObservations(w, httptest.NewRequest("POST", "/api/v2/us-risk/observations/upsert", strings.NewReader(body)))
		if w.Code != 400 {
			t.Fatalf("body %s accepted", body)
		}
	}
}
