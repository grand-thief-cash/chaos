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

func (c *DomainObservationController) SaveUSRiskDaily(w http.ResponseWriter, r *http.Request) {
	var input model.USRiskDailyWrite
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 256<<10))
	var extra any
	if e := decoder.Decode(&input); e != nil || decoder.Decode(&extra) != io.EOF {
		writeJSON(w, 400, apiError{Error: "expected one daily checkpoint"})
		return
	}
	if e := service.PrepareUSRiskDailyWrite(&input, time.Now()); e != nil {
		writeServiceError(w, e)
		return
	}
	inserted, e := c.Svc.Dao.SaveUSRiskDaily(r.Context(), input)
	if errors.Is(e, model.ErrUSRiskStateConflict) {
		writeJSON(w, 409, apiError{Error: e.Error()})
		return
	}
	if errors.Is(e, model.ErrUSRiskDailyInput) {
		writeJSON(w, 400, apiError{Error: e.Error()})
		return
	}
	if e != nil {
		writeServiceError(w, e)
		return
	}
	writeJSON(w, 200, map[string]any{"state_id": input.State.StateID, "inserted": inserted})
}
func (c *DomainObservationController) QueryUSRiskDaily(w http.ResponseWriter, r *http.Request) {
	c.queryUSRiskDaily(w, r, false)
}
func (c *DomainObservationController) QueryUSRiskNotices(w http.ResponseWriter, r *http.Request) {
	c.queryUSRiskDaily(w, r, true)
}
func (c *DomainObservationController) queryUSRiskDaily(w http.ResponseWriter, r *http.Request, notices bool) {
	at := time.Now().UTC()
	limit := 100
	if v := r.URL.Query().Get("as_of"); v != "" {
		x, e := time.Parse(time.RFC3339Nano, v)
		if e != nil || x.After(at) {
			writeJSON(w, 400, apiError{Error: "invalid as_of"})
			return
		}
		at = x
	}
	if v := r.URL.Query().Get("limit"); v != "" {
		x, e := strconv.Atoi(v)
		if e != nil || x < 1 || x > 1000 {
			writeJSON(w, 400, apiError{Error: "invalid limit"})
			return
		}
		limit = x
	}
	if notices {
		rows, e := c.Svc.Dao.USRiskNotices(r.Context(), at, limit)
		if e != nil {
			writeServiceError(w, e)
			return
		}
		writeJSON(w, 200, map[string]any{"data": rows, "as_of": at})
		return
	}
	rows, e := c.Svc.Dao.USRiskDailyStates(r.Context(), at)
	if e != nil {
		writeServiceError(w, e)
		return
	}
	writeJSON(w, 200, map[string]any{"data": rows, "as_of": at})
}
