package controller

import (
	"encoding/json"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
	"net/http"
	"time"
)

func (c *DomainObservationController) UpsertMacroRiskObservations(w http.ResponseWriter, r *http.Request) {
	var rows []model.MacroRiskObservation
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 2<<20)).Decode(&rows); err != nil || len(rows) == 0 || len(rows) > 2000 {
		writeJSON(w, 400, apiError{Error: "expected 1..2000 observations"})
		return
	}
	now := time.Now()
	for i := range rows {
		if err := service.PrepareMacroRiskObservation(&rows[i], now); err != nil {
			writeServiceError(w, err)
			return
		}
	}
	if err := c.Svc.Dao.SaveMacroRiskObservations(r.Context(), rows); err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, 200, map[string]any{"status": "ok", "count": len(rows)})
}
func (c *DomainObservationController) QueryMacroRiskObservations(w http.ResponseWriter, r *http.Request) {
	start := time.Now().AddDate(-2, 0, 0)
	if value := r.URL.Query().Get("start_date"); value != "" {
		var err error
		start, err = time.Parse("2006-01-02", value)
		if err != nil {
			writeJSON(w, 400, apiError{Error: "invalid start_date"})
			return
		}
	}
	if start.Before(time.Now().AddDate(-5, 0, 0)) {
		writeJSON(w, 400, apiError{Error: "maximum history is five years"})
		return
	}
	rows, err := c.Svc.Dao.MacroRiskObservations(r.Context(), start)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, 200, apiResponse[any]{Data: rows})
}
func (c *DomainObservationController) SaveMacroRiskSnapshot(w http.ResponseWriter, r *http.Request) {
	var row model.MacroRiskSnapshot
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&row); err != nil {
		writeJSON(w, 400, apiError{Error: "invalid snapshot"})
		return
	}
	if err := service.ValidateMacroRiskSnapshot(&row, time.Now()); err != nil {
		writeServiceError(w, err)
		return
	}
	if err := c.Svc.Dao.SaveMacroRiskSnapshot(r.Context(), &row); err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, 200, map[string]string{"status": "ok"})
}
func (c *DomainObservationController) LatestMacroRiskSnapshot(w http.ResponseWriter, r *http.Request) {
	row, err := c.Svc.Dao.LatestMacroRiskSnapshot(r.Context())
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, 200, apiResponse[any]{Data: row})
}
func (c *DomainObservationController) QueryMacroRiskAlerts(w http.ResponseWriter, r *http.Request) {
	limit, _ := parseLimitOffset(r)
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	rows, err := c.Svc.Dao.MacroRiskAlerts(r.Context(), limit)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, 200, apiResponse[any]{Data: rows})
}
