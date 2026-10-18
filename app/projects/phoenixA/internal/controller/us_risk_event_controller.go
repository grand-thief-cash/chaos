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

func (c *DomainObservationController) SaveUSRiskEvents(w http.ResponseWriter, r *http.Request) {
	var inputs []model.USRiskEventInput
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 128<<10))
	var extra any
	if e := decoder.Decode(&inputs); e != nil || len(inputs) == 0 || len(inputs) > 20 || decoder.Decode(&extra) != io.EOF {
		writeJSON(w, 400, apiError{Error: "expected1..20 US event inputs"})
		return
	}
	for i := range inputs {
		if e := service.PrepareUSRiskEventInput(&inputs[i], time.Now()); e != nil {
			writeServiceError(w, e)
			return
		}
	}
	rows, e := c.Svc.Dao.SaveUSRiskEvents(r.Context(), inputs)
	if errors.Is(e, model.ErrUSRiskEventInput) {
		writeJSON(w, 400, apiError{Error: e.Error()})
		return
	}
	if e != nil {
		writeServiceError(w, e)
		return
	}
	writeJSON(w, 200, map[string]any{"inserted": len(rows), "data": rows})
}
func (c *DomainObservationController) QueryUSRiskEvents(w http.ResponseWriter, r *http.Request) {
	at := time.Now().UTC()
	limit := 100
	if value := r.URL.Query().Get("as_of"); value != "" {
		t, e := time.Parse(time.RFC3339Nano, value)
		if e != nil || t.After(at) {
			writeJSON(w, 400, apiError{Error: "invalid as_of"})
			return
		}
		at = t
	}
	if value := r.URL.Query().Get("limit"); value != "" {
		n, e := strconv.Atoi(value)
		if e != nil || n < 1 || n > 1000 {
			writeJSON(w, 400, apiError{Error: "invalid limit"})
			return
		}
		limit = n
	}
	rows, e := c.Svc.Dao.USRiskEvents(r.Context(), at, limit)
	if e != nil {
		writeServiceError(w, e)
		return
	}
	writeJSON(w, 200, map[string]any{"data": rows, "as_of": at})
}
