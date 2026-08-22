package controller

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"strings"

	"github.com/go-chi/chi/v5"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
)

type DomainObservationController struct {
	*core.BaseComponent
	Svc *service.DomainObservationService `infra:"dep:svc_domain_observation"`
}

func NewDomainObservationController() *DomainObservationController {
	return &DomainObservationController{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_CTRL_DOMAIN_OBSERVATION),
	}
}

func (c *DomainObservationController) Start(ctx context.Context) error {
	return c.BaseComponent.Start(ctx)
}

func (c *DomainObservationController) Stop(ctx context.Context) error {
	return c.BaseComponent.Stop(ctx)
}

func sourceParam(r *http.Request) (bizConsts.SourceCode, error) {
	return bizConsts.ParseSourceCode(strings.TrimSpace(chi.URLParam(r, "source")))
}

func parseSeriesIDs(value string) ([]int16, error) {
	ids, err := parseUint64ListStrict(value)
	if err != nil {
		return nil, err
	}
	result := make([]int16, 0, len(ids))
	for _, id := range ids {
		if id == 0 || id > 32767 {
			return nil, fmt.Errorf("invalid series_id %d", id)
		}
		result = append(result, int16(id))
	}
	return result, nil
}

func domainDateFilters(r *http.Request) (*model.DomainDateFilters, error) {
	startDate, endDate := dailyDateRange(r)
	filters := &model.DomainDateFilters{StartDate: startDate, EndDate: endDate}
	if r.URL.Query().Has("security_ids") {
		securityIDs, err := parseUint64ListStrict(r.URL.Query().Get("security_ids"))
		if err != nil {
			return nil, err
		}
		filters.SecurityIDs = securityIDs
	}
	if r.URL.Query().Has("series_ids") {
		seriesIDs, err := parseSeriesIDs(r.URL.Query().Get("series_ids"))
		if err != nil {
			return nil, err
		}
		filters.SeriesIDs = seriesIDs
	}
	return filters, nil
}

func ensureObject(raw *json.RawMessage) {
	if len(*raw) == 0 || string(*raw) == "null" {
		*raw = json.RawMessage(`{}`)
	}
}

func (c *DomainObservationController) ListDataSources(w http.ResponseWriter, r *http.Request) {
	rows, err := c.Svc.ListDataSources(r.Context())
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}

func (c *DomainObservationController) ListMacroSeries(w http.ResponseWriter, r *http.Request) {
	rows, err := c.Svc.ListMacroSeries(r.Context())
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}

func (c *DomainObservationController) UpsertMacroIndicators(w http.ResponseWriter, r *http.Request) {
	source, err := sourceParam(r)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: err.Error()})
		return
	}
	var rows []*model.MacroIndicatorDaily
	if err := json.NewDecoder(r.Body).Decode(&rows); err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: "invalid json"})
		return
	}
	for _, row := range rows {
		if row != nil {
			row.Source = source
			row.ObservationDate = normalizeDateYYYYMMDD(row.ObservationDate)
			ensureObject(&row.ExtraJSON)
		}
	}
	if err := c.Svc.BatchUpsertMacroIndicators(r.Context(), rows); err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": "ok", "count": len(rows)})
}

func (c *DomainObservationController) QueryMacroIndicators(w http.ResponseWriter, r *http.Request) {
	filters, err := domainDateFilters(r)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: err.Error()})
		return
	}
	limit, offset := parseLimitOffset(r)
	rows, err := c.Svc.QueryMacroIndicators(r.Context(), chi.URLParam(r, "source"), filters, limit, offset)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	for _, row := range rows {
		row.ObservationDate = normalizeDateYYYYMMDD(row.ObservationDate)
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}

func (c *DomainObservationController) LastMacroIndicatorDates(w http.ResponseWriter, r *http.Request) {
	seriesIDs, err := parseSeriesIDs(r.URL.Query().Get("series_ids"))
	if err != nil || len(seriesIDs) == 0 {
		writeJSON(w, http.StatusBadRequest, apiError{Error: "series_ids is required"})
		return
	}
	rows, err := c.Svc.LastMacroIndicatorDates(r.Context(), chi.URLParam(r, "source"), seriesIDs)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}

func (c *DomainObservationController) UpsertSecurityValuations(w http.ResponseWriter, r *http.Request) {
	source, err := sourceParam(r)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: err.Error()})
		return
	}
	var rows []*model.SecurityValuationDaily
	if err := json.NewDecoder(r.Body).Decode(&rows); err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: "invalid json"})
		return
	}
	for _, row := range rows {
		if row != nil {
			row.Source = source
			row.TradeDate = normalizeDateYYYYMMDD(row.TradeDate)
			ensureObject(&row.ExtraJSON)
		}
	}
	if err := c.Svc.BatchUpsertSecurityValuations(r.Context(), rows); err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": "ok", "count": len(rows)})
}

func (c *DomainObservationController) QuerySecurityValuations(w http.ResponseWriter, r *http.Request) {
	filters, err := domainDateFilters(r)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: err.Error()})
		return
	}
	limit, offset := parseLimitOffset(r)
	rows, err := c.Svc.QuerySecurityValuations(r.Context(), chi.URLParam(r, "source"), filters, limit, offset)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	for _, row := range rows {
		row.TradeDate = normalizeDateYYYYMMDD(row.TradeDate)
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}

func (c *DomainObservationController) LastSecurityValuationDates(w http.ResponseWriter, r *http.Request) {
	securityIDs, err := parseUint64ListStrict(r.URL.Query().Get("security_ids"))
	if err != nil || len(securityIDs) == 0 {
		writeJSON(w, http.StatusBadRequest, apiError{Error: "security_ids is required"})
		return
	}
	rows, err := c.Svc.LastSecurityValuationDates(r.Context(), chi.URLParam(r, "source"), securityIDs)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}

func (c *DomainObservationController) UpsertEarningsConsensus(w http.ResponseWriter, r *http.Request) {
	source, err := sourceParam(r)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: err.Error()})
		return
	}
	var rows []*model.EarningsConsensusSnapshot
	if err := json.NewDecoder(r.Body).Decode(&rows); err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: "invalid json"})
		return
	}
	for _, row := range rows {
		if row != nil {
			row.Source = source
			row.AsOfDate = normalizeDateYYYYMMDD(row.AsOfDate)
			if row.LatestReportDate != nil {
				normalized := normalizeDateYYYYMMDD(*row.LatestReportDate)
				row.LatestReportDate = &normalized
			}
			ensureObject(&row.RatingCountsJSON)
			ensureObject(&row.ExtraJSON)
		}
	}
	if err := c.Svc.BatchUpsertEarningsConsensus(r.Context(), rows); err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"status": "ok", "count": len(rows)})
}

func (c *DomainObservationController) QueryEarningsConsensus(w http.ResponseWriter, r *http.Request) {
	filters, err := domainDateFilters(r)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: err.Error()})
		return
	}
	limit, offset := parseLimitOffset(r)
	rows, err := c.Svc.QueryEarningsConsensus(r.Context(), chi.URLParam(r, "source"), filters, limit, offset)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	for _, row := range rows {
		row.AsOfDate = normalizeDateYYYYMMDD(row.AsOfDate)
		if row.LatestReportDate != nil {
			normalized := normalizeDateYYYYMMDD(*row.LatestReportDate)
			row.LatestReportDate = &normalized
		}
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}

func (c *DomainObservationController) LastEarningsConsensusDates(w http.ResponseWriter, r *http.Request) {
	securityIDs, err := parseUint64ListStrict(r.URL.Query().Get("security_ids"))
	if err != nil || len(securityIDs) == 0 {
		writeJSON(w, http.StatusBadRequest, apiError{Error: "security_ids is required"})
		return
	}
	rows, err := c.Svc.LastEarningsConsensusDates(r.Context(), chi.URLParam(r, "source"), securityIDs)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: rows})
}
