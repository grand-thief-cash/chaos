// Package runquery holds the pure query-parameter parsing/normalizing logic
// for run-listing endpoints. It deliberately depends only on stdlib and
// internal/consts so it stays unit-testable (the api package itself cannot
// run under `go test` because of a framework-level flag conflict).
package runquery

import (
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"time"

	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
)

// RecentRunsWindowHours is how long finished runs remain on the recent-runs
// view before they age out of the default window.
const RecentRunsWindowHours = 72

// Filters is the parsed form of the shared run-list query params.
type Filters struct {
	Statuses  []bizConsts.RunStatus
	From      *time.Time
	To        *time.Time
	Limit     int
	Offset    int
	TimeField string
}

// ParseFilters reads status/from/to/limit/offset/time_field with a
// caller-chosen default limit (views that legitimately list more rows use a
// higher default than the shared 50).
func ParseFilters(r *http.Request, defaultLimit int) Filters {
	q := r.URL.Query()
	f := Filters{Limit: defaultLimit}
	if v := q.Get("limit"); v != "" {
		if i, err := strconv.Atoi(v); err == nil && i > 0 && i <= 500 {
			f.Limit = i
		}
	}
	if v := q.Get("offset"); v != "" {
		if i, err := strconv.Atoi(v); err == nil && i >= 0 {
			f.Offset = i
		}
	}
	if v := q.Get("status"); v != "" {
		for _, p := range strings.Split(v, ",") {
			p = strings.TrimSpace(strings.ToUpper(p))
			if p == "" {
				continue
			}
			f.Statuses = append(f.Statuses, bizConsts.RunStatus(p))
		}
	}
	parseTime := func(key string) *time.Time {
		if s := strings.TrimSpace(q.Get(key)); s != "" {
			if t, err := time.Parse(time.RFC3339, s); err == nil {
				return &t
			}
		}
		return nil
	}
	f.From = parseTime("from")
	f.To = parseTime("to")
	f.TimeField = strings.TrimSpace(strings.ToLower(q.Get("time_field"))) // scheduled_time|start_time|end_time
	return f
}

// ParseTaskIDFilter reads the optional ?task_id= filter. Returns 0 when absent.
func ParseTaskIDFilter(r *http.Request) (int64, error) {
	v := strings.TrimSpace(r.URL.Query().Get("task_id"))
	if v == "" {
		return 0, nil
	}
	id, err := strconv.ParseInt(v, 10, 64)
	if err != nil || id <= 0 {
		return 0, fmt.Errorf("invalid task_id %q", v)
	}
	return id, nil
}

// ResolveRecentRunDefaults applies the recent-runs view defaults: with no
// explicit time window the view covers the last RecentRunsWindowHours of
// start_time, and an empty timeField resolves to start_time (a run scheduled
// days ago but started recently must stay visible).
func ResolveRecentRunDefaults(from, to *time.Time, timeField string, now time.Time) (*time.Time, string) {
	if from == nil && to == nil {
		windowStart := now.Add(-time.Duration(RecentRunsWindowHours) * time.Hour)
		from = &windowStart
	}
	if timeField == "" {
		timeField = "start_time"
	}
	return from, timeField
}
