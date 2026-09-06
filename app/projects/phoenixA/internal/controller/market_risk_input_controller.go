package controller

import (
	"context"
	"fmt"
	"net/http"
	"strconv"
	"strings"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/service"
)

type MarketRiskInputController struct {
	*core.BaseComponent
	Svc *service.MarketRiskInputService `infra:"dep:svc_market_risk_input"`
}

func NewMarketRiskInputController() *MarketRiskInputController {
	return &MarketRiskInputController{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_CTRL_MARKET_RISK_INPUT),
	}
}

func (c *MarketRiskInputController) Start(ctx context.Context) error {
	return c.BaseComponent.Start(ctx)
}

func (c *MarketRiskInputController) Stop(ctx context.Context) error {
	return c.BaseComponent.Stop(ctx)
}

func parseZhAMarketBreadthQuery(r *http.Request) (string, int, error) {
	query := r.URL.Query()
	asOfDate := strings.TrimSpace(query.Get("as_of_date"))
	lookbackDays := 120
	if query.Has("lookback_days") {
		value, err := strconv.Atoi(strings.TrimSpace(query.Get("lookback_days")))
		if err != nil {
			return "", 0, fmt.Errorf("lookback_days must be an integer")
		}
		lookbackDays = value
	}
	if err := service.ValidateZhAMarketBreadthQuery(asOfDate, lookbackDays); err != nil {
		return "", 0, err
	}
	return asOfDate, lookbackDays, nil
}

// QueryZhADaily returns a bounded time series of cross-sectional risk inputs.
// It is intentionally GET-only and performs no persistence or workflow side effect.
func (c *MarketRiskInputController) QueryZhADaily(w http.ResponseWriter, r *http.Request) {
	asOfDate, lookbackDays, err := parseZhAMarketBreadthQuery(r)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, apiError{Error: err.Error()})
		return
	}
	result, err := c.Svc.QueryZhAMarketBreadth(r.Context(), asOfDate, lookbackDays)
	if err != nil {
		writeServiceError(w, err)
		return
	}
	for _, row := range result.Rows {
		if row != nil {
			row.TradeDate = normalizeDateYYYYMMDD(row.TradeDate)
		}
	}
	result.AsOfDate = normalizeDateYYYYMMDD(result.AsOfDate)
	writeJSON(w, http.StatusOK, apiResponse[any]{Data: result})
}
