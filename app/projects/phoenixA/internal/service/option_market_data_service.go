package service

import (
	"context"
	"errors"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/consts"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
)

type OptionMarketDataService struct {
	*core.BaseComponent
	Dao *dao.OptionMarketDataDao `infra:"dep:dao_option_market_data"`
}

func NewOptionMarketDataService() *OptionMarketDataService {
	return &OptionMarketDataService{
		BaseComponent: core.NewBaseComponent(
			bizConsts.COMP_SVC_OPTION_MARKET_DATA,
			consts.COMPONENT_LOGGING,
		),
	}
}

func (s *OptionMarketDataService) Start(ctx context.Context) error {
	if s.Dao == nil {
		return errors.New("option market data DAO is nil")
	}
	return s.BaseComponent.Start(ctx)
}

func (s *OptionMarketDataService) Stop(ctx context.Context) error {
	return s.BaseComponent.Stop(ctx)
}

func normalizeOptionQVIXLineage(row *model.OptionQVIXDaily) {
	if row.Source == "" {
		row.Source = "OPTBBS"
	}
	if row.Methodology == "" {
		row.Methodology = "PROVIDER_OHLC"
	}
}

func normalizeOptionQVIXQuality(row *model.OptionQVIXDaily) {
	if row == nil || (row.Open == nil && row.High == nil && row.Low == nil) {
		return
	}
	valid := row.Open != nil && row.High != nil && row.Low != nil && row.Close != nil
	if valid {
		open, high, low, close := *row.Open, *row.High, *row.Low, *row.Close
		valid = high >= open && high >= close && high >= low &&
			low <= open && low <= close && low <= high
	}
	if valid {
		return
	}
	// The provider close is still a useful daily observation, but contradictory
	// intraday extrema must not be presented as genuine OHLC. Keep the row and
	// make the degradation explicit in its versioned lineage.
	row.Open = nil
	row.High = nil
	row.Low = nil
	row.Methodology = "PROVIDER_CLOSE_ONLY_INVALID_OHLC"
}

func (s *OptionMarketDataService) BatchUpsertOptionQVIX(
	ctx context.Context, rows []*model.OptionQVIXDaily,
) error {
	for _, row := range rows {
		if row == nil || row.Symbol == "" || row.TradeDate == "" || row.Close == nil {
			return NewValidationError("symbol, trade_date and close are required")
		}
		normalizeOptionQVIXLineage(row)
		normalizeOptionQVIXQuality(row)
	}
	return s.Dao.BatchUpsertOptionQVIX(ctx, rows)
}

func (s *OptionMarketDataService) BatchUpsertOptionDailyStats(
	ctx context.Context, rows []*model.OptionDailyStats,
) error {
	for _, row := range rows {
		if row == nil || row.Exchange == "" || row.UnderlyingSecurityID == 0 ||
			row.TradeDate == "" {
			return NewValidationError(
				"exchange, underlying_security_id and trade_date are required",
			)
		}
	}
	return s.Dao.BatchUpsertOptionDailyStats(ctx, rows)
}

func (s *OptionMarketDataService) BatchUpsertCFFEXIndexOptions(
	ctx context.Context, rows []*model.CFFEXIndexOptionDaily,
) error {
	for _, row := range rows {
		if row == nil || row.ContractCode == "" || row.TradeDate == "" ||
			row.ProductCode == "" || row.ContractMonth == "" ||
			(row.OptionType != "C" && row.OptionType != "P") ||
			row.StrikePrice <= 0 || row.SourceFile == "" {
			return NewValidationError(
				"contract_code, trade_date, product_code, contract_month, valid option_type, positive strike_price and source_file are required",
			)
		}
	}
	return s.Dao.BatchUpsertCFFEXIndexOptions(ctx, rows)
}

func (s *OptionMarketDataService) QueryOptionQVIX(
	ctx context.Context, f *model.OptionMarketDataFilters, limit, offset int,
) ([]*model.OptionQVIXDaily, error) {
	return s.Dao.QueryOptionQVIX(
		ctx,
		f,
		dailyDataQueryLimit(limit),
		offset,
	)
}

func (s *OptionMarketDataService) QueryOptionDailyStats(
	ctx context.Context, f *model.OptionMarketDataFilters, limit, offset int,
) ([]*model.OptionDailyStats, error) {
	return s.Dao.QueryOptionDailyStats(
		ctx,
		f,
		dailyDataQueryLimit(limit),
		offset,
	)
}

func (s *OptionMarketDataService) QueryCFFEXIndexOptions(
	ctx context.Context, f *model.OptionMarketDataFilters, limit, offset int,
) ([]*model.CFFEXIndexOptionDaily, error) {
	return s.Dao.QueryCFFEXIndexOptions(
		ctx,
		f,
		dailyDataQueryLimit(limit),
		offset,
	)
}

func (s *OptionMarketDataService) LastOptionQVIXDates(
	ctx context.Context, symbols []string, source string,
) (map[string]string, error) {
	return s.Dao.LastOptionQVIXDates(ctx, symbols, source)
}

func (s *OptionMarketDataService) LastOptionDailyStatsDates(
	ctx context.Context, exchanges []string,
) (map[string]string, error) {
	return s.Dao.LastOptionDailyStatsDates(ctx, exchanges)
}

func (s *OptionMarketDataService) LastCFFEXIndexOptionDates(
	ctx context.Context, products []string,
) (map[string]string, error) {
	return s.Dao.LastCFFEXIndexOptionDates(ctx, products)
}
