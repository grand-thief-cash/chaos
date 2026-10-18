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

func (c *DomainObservationController) UpsertMacroRiskReleases(w http.ResponseWriter, r *http.Request) {
	var rows []model.MacroRiskRelease
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 2<<20))
	if err := decoder.Decode(&rows); err != nil || len(rows) == 0 || len(rows) > 2000 {
		writeJSON(w, 400, apiError{Error: "expected 1..2000 release captures"})
		return
	}
	var extra any
	if decoder.Decode(&extra) != io.EOF {
		writeJSON(w, 400, apiError{Error: "unexpected trailing JSON"})
		return
	}
	now := time.Now()
	for i := range rows {
		if err := service.PrepareMacroRiskRelease(&rows[i], now); err != nil {
			writeServiceError(w, err)
			return
		}
	}
	n, err := c.Svc.Dao.SaveMacroRiskReleases(r.Context(), rows)
	if errors.Is(err, model.ErrMacroReleaseCaptureConflict) {
		writeJSON(w, 409, apiError{Error: err.Error()})
		return
	}
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, 200, map[string]any{"status": "ok", "received": len(rows), "inserted": n})
}

func (c *DomainObservationController) QueryMacroRiskReleases(w http.ResponseWriter, r *http.Request) {
	now := time.Now()
	start := now.AddDate(0, -18, 0)
	asOf := now
	limit := 5000
	offset := 0
	if value := r.URL.Query().Get("start_date"); value != "" {
		var err error
		start, err = time.Parse("2006-01-02", value)
		if err != nil {
			writeJSON(w, 400, apiError{Error: "invalid start_date"})
			return
		}
	}
	if value := r.URL.Query().Get("as_of"); value != "" {
		var err error
		asOf, err = time.Parse(time.RFC3339Nano, value)
		if err != nil || asOf.After(now) {
			writeJSON(w, 400, apiError{Error: "invalid as_of"})
			return
		}
	}
	if r.URL.Query().Get("start_date") == "" {
		start = asOf.AddDate(0, -18, 0)
	}
	if value := r.URL.Query().Get("limit"); value != "" {
		var err error
		limit, err = strconv.Atoi(value)
		if err != nil || limit < 1 || limit > 5000 {
			writeJSON(w, 400, apiError{Error: "limit must be between 1 and 5000"})
			return
		}
	}
	if value := r.URL.Query().Get("offset"); value != "" {
		var err error
		offset, err = strconv.Atoi(value)
		if err != nil || offset < 0 {
			writeJSON(w, 400, apiError{Error: "invalid offset"})
			return
		}
	}
	rows, err := c.Svc.Dao.MacroRiskReleases(r.Context(), start, asOf, limit+1, offset)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	hasMore := len(rows) > limit
	var nextOffset *int
	if hasMore {
		rows = rows[:limit]
		next := offset + limit
		nextOffset = &next
	}
	writeJSON(w, 200, map[string]any{"data": rows, "as_of": asOf.UTC(), "has_more": hasMore,
		"offset": offset, "next_offset": nextOffset})
}
