package service

import (
	"context"
	"errors"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/logging"
	infraRedis "github.com/grand-thief-cash/chaos/app/infra/go/application/components/redis"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/consts"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/cache"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	redislib "github.com/redis/go-redis/v9"
)

const (
	ZhAMarketBreadthScope       = "FULL_SH_SZ_STOCK_UNIVERSE"
	ZhAMarketBreadthMethodology = "zh-a-market-breadth-v0.1.0"
	minBreadthCoverage          = 0.85
	minAnalyticCoverage         = 0.70
)

type MarketRiskInputService struct {
	*core.BaseComponent
	Dao       *dao.MarketRiskInputDao    `infra:"dep:dao_market_risk_input"`
	RedisComp *infraRedis.RedisComponent `infra:"dep:redis?"`
}

func NewMarketRiskInputService() *MarketRiskInputService {
	return &MarketRiskInputService{
		BaseComponent: core.NewBaseComponent(
			bizConsts.COMP_SVC_MARKET_RISK_INPUT,
			consts.COMPONENT_LOGGING,
		),
	}
}

func (s *MarketRiskInputService) Start(ctx context.Context) error {
	if s.Dao == nil {
		return errors.New("market risk input DAO is nil")
	}
	return s.BaseComponent.Start(ctx)
}

func (s *MarketRiskInputService) Stop(ctx context.Context) error {
	return s.BaseComponent.Stop(ctx)
}

func (s *MarketRiskInputService) redisClient() redislib.UniversalClient {
	if s.RedisComp == nil {
		return nil
	}
	return s.RedisComp.Client()
}

func ValidateZhAMarketBreadthQuery(asOfDate string, lookbackDays int) error {
	if lookbackDays < 1 || lookbackDays > 500 {
		return NewValidationError("lookback_days must be between 1 and 500")
	}
	if asOfDate == "" {
		return nil
	}
	parsed, err := time.Parse("2006-01-02", asOfDate)
	if err != nil || parsed.Format("2006-01-02") != asOfDate {
		return NewValidationError("as_of_date must use YYYY-MM-DD")
	}
	return nil
}

func ClassifyZhAMarketBreadthQuality(row *model.ZhAMarketBreadthRow) {
	row.QualityWarnings = []string{}
	if row.EligibleSecurityCount <= 0 || row.ObservedSecurityCount <= 0 || row.CoverageRatio == nil {
		row.QualityStatus = "UNKNOWN"
		row.QualityWarnings = append(row.QualityWarnings, "MARKET_BREADTH_EMPTY")
		return
	}
	if *row.CoverageRatio < minBreadthCoverage {
		row.QualityWarnings = append(row.QualityWarnings, "SECURITY_BAR_COVERAGE_LOW")
	}
	analyticDenominator := float64(row.ObservedSecurityCount)
	if float64(row.MA20ObservationCount)/analyticDenominator < minAnalyticCoverage {
		row.QualityWarnings = append(row.QualityWarnings, "MA20_COVERAGE_LOW")
	}
	if float64(row.MA60ObservationCount)/analyticDenominator < minAnalyticCoverage {
		row.QualityWarnings = append(row.QualityWarnings, "MA60_COVERAGE_LOW")
	}
	if row.MeanMarketCorrelation20D == nil ||
		float64(row.CorrelationObservationCount)/analyticDenominator < minAnalyticCoverage {
		row.QualityWarnings = append(row.QualityWarnings, "CORRELATION_COVERAGE_LOW")
	}
	if len(row.QualityWarnings) > 0 {
		row.QualityStatus = "DEGRADED"
		return
	}
	row.QualityStatus = "VALID"
}

func (s *MarketRiskInputService) QueryZhAMarketBreadth(
	ctx context.Context,
	asOfDate string,
	lookbackDays int,
) (*model.ZhAMarketBreadthResponse, error) {
	if err := ValidateZhAMarketBreadthQuery(asOfDate, lookbackDays); err != nil {
		return nil, err
	}
	cacheKey := bizConsts.BuildZhAMarketBreadthCacheKey(
		ZhAMarketBreadthMethodology,
		asOfDate,
		lookbackDays,
	)
	if cached, hit, err := cache.GetJSON[model.ZhAMarketBreadthResponse](ctx, s.redisClient(), cacheKey); err == nil && hit {
		cached.Cached = true
		cached.CacheTTLSeconds = bizConsts.RedisCacheTTLSecondsZhAMarketBreadth
		return &cached, nil
	} else if err != nil {
		logging.Warnf(ctx, "zh-a market breadth redis cache get failed: %v", err)
	}
	rows, err := s.Dao.QueryZhAMarketBreadth(ctx, asOfDate, lookbackDays)
	if err != nil {
		return nil, err
	}
	for _, row := range rows {
		if row != nil {
			ClassifyZhAMarketBreadthQuality(row)
		}
	}
	effectiveAsOfDate := ""
	if len(rows) > 0 && rows[len(rows)-1] != nil {
		effectiveAsOfDate = rows[len(rows)-1].TradeDate
	}
	result := &model.ZhAMarketBreadthResponse{
		Market:             "zh_a",
		AssetType:          "stock",
		Exchanges:          []string{"SH", "SZ"},
		RequestedAsOfDate:  asOfDate,
		AsOfDate:           effectiveAsOfDate,
		LookbackDays:       lookbackDays,
		BreadthScope:       ZhAMarketBreadthScope,
		MethodologyVersion: ZhAMarketBreadthMethodology,
		SourceTable:        "ods.bars_stock_zh_a_daily_nf",
		CorrelationMethod:  "MEAN_STOCK_TO_EQUAL_WEIGHT_MARKET_CORRELATION_20D",
		Cached:             false,
		CacheTTLSeconds:    bizConsts.RedisCacheTTLSecondsZhAMarketBreadth,
		Rows:               rows,
	}
	if err := cache.SetJSON(
		ctx,
		s.redisClient(),
		cacheKey,
		time.Duration(bizConsts.RedisCacheTTLSecondsZhAMarketBreadth)*time.Second,
		result,
	); err != nil {
		logging.Warnf(ctx, "zh-a market breadth redis cache set failed: %v", err)
	}
	return result, nil
}
