package controller

import (
	"encoding/json"
	"errors"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
	"io"
	"net/http"
	"strconv"
	"time"
)

func (c *DomainObservationController) UpsertUSRiskObservations(w http.ResponseWriter, r *http.Request) {
	var rows []model.USRiskObservation
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4<<20))
	if e := decoder.Decode(&rows); e != nil || len(rows) == 0 || len(rows) > 2000 {
		writeJSON(w, 400, apiError{Error: "expected1..2000 US risk captures"})
		return
	}
	var extra any
	if decoder.Decode(&extra) != io.EOF {
		writeJSON(w, 400, apiError{Error: "unexpected trailing JSON"})
		return
	}
	now := time.Now()
	for i := range rows {
		if e := service.PrepareUSRiskObservation(&rows[i], now); e != nil {
			writeServiceError(w, e)
			return
		}
	}
	n, e := c.Svc.Dao.SaveUSRiskObservations(r.Context(), rows)
	if errors.Is(e, model.ErrUSRiskCaptureConflict) {
		writeJSON(w, 409, apiError{Error: e.Error()})
		return
	}
	if e != nil {
		writeServiceError(w, e)
		return
	}
	writeJSON(w, 200, map[string]any{"status": "ok", "received": len(rows), "inserted": n})
}

func (c *DomainObservationController) queryUSRisk(w http.ResponseWriter, r *http.Request, latest bool) {
	now := time.Now().UTC()
	asOf := now
	limit, offset := 1000, 0
	q := r.URL.Query()
	metric, frequency := q.Get("metric"), q.Get("frequency")
	if metric != "" && !service.IsUSRiskMetric(metric) {
		writeJSON(w, 400, apiError{Error: "unknown metric"})
		return
	}
	if !latest && metric == "" {
		writeJSON(w, 400, apiError{Error: "history requires one metric"})
		return
	}
	if frequency != "" && frequency != "quote" && frequency != "daily" {
		writeJSON(w, 400, apiError{Error: "invalid frequency"})
		return
	}
	if v := q.Get("as_of"); v != "" {
		t, e := time.Parse(time.RFC3339Nano, v)
		if e != nil || t.After(now) {
			writeJSON(w, 400, apiError{Error: "invalid as_of"})
			return
		}
		asOf = t.UTC()
	}
	start := asOf.AddDate(0, -3, 0).Format("2006-01-02")
	if v := q.Get("start_date"); v != "" {
		_, e := time.Parse("2006-01-02", v)
		if e != nil {
			writeJSON(w, 400, apiError{Error: "invalid start_date"})
			return
		}
		start = v
	}
	for name, dest := range map[string]*int{"limit": &limit, "offset": &offset} {
		if v := q.Get(name); v != "" {
			n, e := strconv.Atoi(v)
			if e != nil || n < 0 || (name == "limit" && (n < 1 || n > 5000)) {
				writeJSON(w, 400, apiError{Error: "invalid limit/offset"})
				return
			}
			*dest = n
		}
	}
	rows, e := c.Svc.Dao.USRiskObservations(r.Context(), metric, frequency, start, asOf, limit+1, offset, latest)
	if e != nil {
		writeServiceError(w, e)
		return
	}
	hasMore := !latest && len(rows) > limit
	var nextOffset *int
	if hasMore {
		rows = rows[:limit]
		next := offset + limit
		nextOffset = &next
	}
	writeJSON(w, 200, map[string]any{"data": rows, "as_of": asOf, "has_more": hasMore, "next_offset": nextOffset, "offset": offset})
}
func (c *DomainObservationController) QueryUSRiskObservations(w http.ResponseWriter, r *http.Request) {
	c.queryUSRisk(w, r, false)
}
func (c *DomainObservationController) LatestUSRiskObservations(w http.ResponseWriter, r *http.Request) {
	c.queryUSRisk(w, r, true)
}
