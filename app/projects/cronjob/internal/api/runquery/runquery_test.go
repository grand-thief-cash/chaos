package runquery

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

// TestResolveRecentRunDefaults pins the recent-runs view window: with no
// explicit time filters the view covers the last 72h of start_time (finished
// runs stay visible ~3 days instead of vanishing on completion); any explicit
// from/to keeps caller semantics, and an explicit timeField is preserved.
func TestResolveRecentRunDefaults(t *testing.T) {
	now := time.Date(2026, 8, 30, 12, 0, 0, 0, time.UTC)

	from, tf := ResolveRecentRunDefaults(nil, nil, "", now)
	if from == nil {
		t.Fatal("expected default window start, got nil")
	}
	if got := now.Sub(*from); got != 72*time.Hour {
		t.Fatalf("default window = %v, want 72h", got)
	}
	if tf != "start_time" {
		t.Fatalf("default timeField = %q, want start_time", tf)
	}

	explicitFrom := now.Add(-2 * time.Hour)
	from, tf = ResolveRecentRunDefaults(&explicitFrom, nil, "", now)
	if from != &explicitFrom {
		t.Fatal("explicit from must be preserved")
	}
	if tf != "start_time" {
		t.Fatalf("timeField with explicit from = %q, want start_time", tf)
	}

	from, tf = ResolveRecentRunDefaults(nil, &now, "end_time", now)
	if from != nil {
		t.Fatal("explicit to alone must not inject a window start")
	}
	if tf != "end_time" {
		t.Fatalf("explicit timeField = %q, want end_time", tf)
	}
}

// TestParseTaskIDFilter covers the optional ?task_id= filter: absent -> 0,
// valid -> id, invalid -> error (400 at the controller).
func TestParseTaskIDFilter(t *testing.T) {
	mk := func(query string) *http.Request {
		return httptest.NewRequest("GET", "/api/v1/runs/active"+query, nil)
	}

	id, err := ParseTaskIDFilter(mk(""))
	if id != 0 || err != nil {
		t.Fatalf("absent task_id: got (%d, %v), want (0, nil)", id, err)
	}

	id, err = ParseTaskIDFilter(mk("?task_id=6"))
	if id != 6 || err != nil {
		t.Fatalf("valid task_id: got (%d, %v), want (6, nil)", id, err)
	}

	if _, err = ParseTaskIDFilter(mk("?task_id=abc")); err == nil {
		t.Fatal("non-numeric task_id should error")
	}
	if _, err = ParseTaskIDFilter(mk("?task_id=0")); err == nil {
		t.Fatal("task_id=0 should error")
	}
	if _, err = ParseTaskIDFilter(mk("?task_id=-3")); err == nil {
		t.Fatal("negative task_id should error")
	}
}

// TestParseFilters pins the shared query parsing, including the caller-chosen
// default limit for views that list more than the usual 50 rows.
func TestParseFilters(t *testing.T) {
	r := httptest.NewRequest("GET", "/api/v1/runs/active", nil)
	f := ParseFilters(r, 200)
	if f.Limit != 200 {
		t.Fatalf("default limit = %d, want 200", f.Limit)
	}
	if f.From != nil || f.To != nil {
		t.Fatal("no time params must yield nil windows")
	}
	if len(f.Statuses) != 0 {
		t.Fatal("no status param must yield empty statuses")
	}

	r = httptest.NewRequest("GET", "/api/v1/runs/active?limit=25&offset=50&status=running,callback_pending&time_field=end_time&from=2026-08-27T00:00:00Z", nil)
	f = ParseFilters(r, 200)
	if f.Limit != 25 || f.Offset != 50 {
		t.Fatalf("limit/offset = %d/%d, want 25/50", f.Limit, f.Offset)
	}
	if len(f.Statuses) != 2 || f.Statuses[0] != "RUNNING" || f.Statuses[1] != "CALLBACK_PENDING" {
		t.Fatalf("statuses = %v, want [RUNNING CALLBACK_PENDING]", f.Statuses)
	}
	if f.TimeField != "end_time" {
		t.Fatalf("timeField = %q, want end_time", f.TimeField)
	}
	if f.From == nil || f.From.UTC().Format(time.RFC3339) != "2026-08-27T00:00:00Z" {
		t.Fatalf("from = %v, want 2026-08-27T00:00:00Z", f.From)
	}

	r = httptest.NewRequest("GET", "/api/v1/runs/active?limit=99999", nil)
	f = ParseFilters(r, 200)
	if f.Limit != 200 {
		t.Fatalf("over-cap limit = %d, want fallback to default 200", f.Limit)
	}
}
