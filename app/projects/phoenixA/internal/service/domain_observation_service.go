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

type DomainObservationService struct {
	*core.BaseComponent
	Dao     *dao.DomainObservationDao `infra:"dep:dao_domain_observation"`
	Resolve *ResolveCache             `infra:"dep:svc_resolve_cache"`
}

func NewDomainObservationService() *DomainObservationService {
	return &DomainObservationService{
		BaseComponent: core.NewBaseComponent(
			bizConsts.COMP_SVC_DOMAIN_OBSERVATION,
			consts.COMPONENT_LOGGING,
		),
	}
}

func (s *DomainObservationService) Start(ctx context.Context) error {
	if s.Dao == nil || s.Resolve == nil {
		return errors.New("domain observation dependencies are nil")
	}
	return s.BaseComponent.Start(ctx)
}

func (s *DomainObservationService) Stop(ctx context.Context) error {
	return s.BaseComponent.Stop(ctx)
}

func validateDomainSource(source string) (bizConsts.SourceCode, error) {
	parsed, err := bizConsts.ParseSourceCode(source)
	if err != nil {
		return "", NewValidationError("%s", err.Error())
	}
	return parsed, nil
}

func (s *DomainObservationService) ListDataSources(ctx context.Context) ([]*model.DataSourceRegistry, error) {
	return s.Dao.ListDataSources(ctx)
}

func (s *DomainObservationService) ListMacroSeries(ctx context.Context) ([]*model.MacroSeriesRegistry, error) {
	return s.Dao.ListMacroSeries(ctx)
}

func (s *DomainObservationService) BatchUpsertMacroIndicators(ctx context.Context, rows []*model.MacroIndicatorDaily) error {
	known, err := s.Dao.ListMacroSeries(ctx)
	if err != nil {
		return err
	}
	knownIDs := make(map[int16]struct{}, len(known))
	for _, row := range known {
		knownIDs[row.SeriesID] = struct{}{}
	}
	for _, row := range rows {
		if row == nil || row.SeriesID <= 0 || row.ObservationDate == "" || row.Source == "" {
			return NewValidationError("series_id, observation_date and source are required")
		}
		if _, ok := knownIDs[row.SeriesID]; !ok {
			return NewValidationError("unknown macro series_id %d", row.SeriesID)
		}
	}
	return s.Dao.BatchUpsertMacroIndicators(ctx, rows)
}

func (s *DomainObservationService) QueryMacroIndicators(ctx context.Context, source string, f *model.DomainDateFilters, limit, offset int) ([]*model.MacroIndicatorDaily, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	return s.Dao.QueryMacroIndicators(ctx, parsed, f, dailyDataQueryLimit(limit), offset)
}

func (s *DomainObservationService) LastMacroIndicatorDates(ctx context.Context, source string, seriesIDs []int16) (map[int16]string, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	if len(seriesIDs) == 0 {
		return nil, NewValidationError("series_ids is required")
	}
	return s.Dao.LastMacroIndicatorDates(ctx, parsed, seriesIDs)
}

func (s *DomainObservationService) ListIndustrySeries(ctx context.Context) ([]*model.IndustrySeriesRegistry, error) {
	return s.Dao.ListIndustrySeries(ctx)
}

func (s *DomainObservationService) BatchUpsertIndustryIndicators(ctx context.Context, rows []*model.IndustryIndicatorObservation) error {
	known, err := s.Dao.ListIndustrySeries(ctx)
	if err != nil {
		return err
	}
	knownIDs := make(map[int16]struct{}, len(known))
	for _, row := range known {
		knownIDs[row.SeriesID] = struct{}{}
	}
	for _, row := range rows {
		if row == nil || row.SeriesID <= 0 || row.ObservationDate == "" || row.Source == "" {
			return NewValidationError("series_id, observation_date and source are required")
		}
		if _, ok := knownIDs[row.SeriesID]; !ok {
			return NewValidationError("unknown industry series_id %d", row.SeriesID)
		}
	}
	return s.Dao.BatchUpsertIndustryIndicators(ctx, rows)
}

func (s *DomainObservationService) QueryIndustryIndicators(ctx context.Context, source string, f *model.DomainDateFilters, limit, offset int) ([]*model.IndustryIndicatorObservation, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	return s.Dao.QueryIndustryIndicators(ctx, parsed, f, dailyDataQueryLimit(limit), offset)
}

func (s *DomainObservationService) LastIndustryIndicatorDates(ctx context.Context, source string, seriesIDs []int16) (map[int16]string, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	if len(seriesIDs) == 0 {
		return nil, NewValidationError("series_ids is required")
	}
	return s.Dao.LastIndustryIndicatorDates(ctx, parsed, seriesIDs)
}

func (s *DomainObservationService) ListCommoditySpots(ctx context.Context) ([]*model.CommoditySpotRegistry, error) {
	return s.Dao.ListCommoditySpots(ctx)
}

func (s *DomainObservationService) BatchUpsertCommoditySpots(ctx context.Context, rows []*model.CommoditySpotDaily) error {
	known, err := s.Dao.ListCommoditySpots(ctx)
	if err != nil {
		return err
	}
	knownIDs := make(map[int16]struct{}, len(known))
	for _, row := range known {
		knownIDs[row.SpotID] = struct{}{}
	}
	for _, row := range rows {
		if row == nil || row.SpotID <= 0 || row.QuoteDate == "" || row.Source == "" {
			return NewValidationError("spot_id, quote_date and source are required")
		}
		if _, ok := knownIDs[row.SpotID]; !ok {
			return NewValidationError("unknown commodity spot_id %d", row.SpotID)
		}
	}
	return s.Dao.BatchUpsertCommoditySpots(ctx, rows)
}

func (s *DomainObservationService) QueryCommoditySpots(ctx context.Context, source string, f *model.DomainDateFilters, limit, offset int) ([]*model.CommoditySpotDaily, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	return s.Dao.QueryCommoditySpots(ctx, parsed, f, dailyDataQueryLimit(limit), offset)
}

func (s *DomainObservationService) LastCommoditySpotDates(ctx context.Context, source string, spotIDs []int16) (map[int16]string, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	if len(spotIDs) == 0 {
		return nil, NewValidationError("spot_ids is required")
	}
	return s.Dao.LastCommoditySpotDates(ctx, parsed, spotIDs)
}

func (s *DomainObservationService) BatchUpsertSecurityValuations(ctx context.Context, rows []*model.SecurityValuationDaily) error {
	securityIDs := make([]uint64, 0, len(rows))
	for _, row := range rows {
		if row == nil || row.SecurityID == 0 || row.TradeDate == "" || row.Source == "" {
			return NewValidationError("security_id, trade_date and source are required")
		}
		securityIDs = append(securityIDs, row.SecurityID)
	}
	if err := s.Resolve.ValidateSecurityIDsExist(ctx, securityIDs); err != nil {
		return err
	}
	return s.Dao.BatchUpsertSecurityValuations(ctx, rows)
}

func (s *DomainObservationService) QuerySecurityValuations(ctx context.Context, source string, f *model.DomainDateFilters, limit, offset int) ([]*model.SecurityValuationDaily, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	return s.Dao.QuerySecurityValuations(ctx, parsed, f, dailyDataQueryLimit(limit), offset)
}

func (s *DomainObservationService) LastSecurityValuationDates(ctx context.Context, source string, securityIDs []uint64) (map[uint64]string, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	if len(securityIDs) == 0 {
		return nil, NewValidationError("security_ids is required")
	}
	return s.Dao.LastSecurityValuationDates(ctx, parsed, securityIDs)
}

func (s *DomainObservationService) BatchUpsertEarningsConsensus(ctx context.Context, rows []*model.EarningsConsensusSnapshot) error {
	securityIDs := make([]uint64, 0, len(rows))
	for _, row := range rows {
		if row == nil || row.SecurityID == 0 || row.AsOfDate == "" || row.FiscalYear == 0 || row.Source == "" {
			return NewValidationError("security_id, as_of_date, fiscal_year and source are required")
		}
		if row.FiscalYear < 1900 || row.FiscalYear > 2200 {
			return NewValidationError("fiscal_year must be between 1900 and 2200")
		}
		securityIDs = append(securityIDs, row.SecurityID)
	}
	if err := s.Resolve.ValidateSecurityIDsExist(ctx, securityIDs); err != nil {
		return err
	}
	return s.Dao.BatchUpsertEarningsConsensus(ctx, rows)
}

func (s *DomainObservationService) QueryEarningsConsensus(ctx context.Context, source string, f *model.DomainDateFilters, limit, offset int) ([]*model.EarningsConsensusSnapshot, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	return s.Dao.QueryEarningsConsensus(ctx, parsed, f, dailyDataQueryLimit(limit), offset)
}

func (s *DomainObservationService) LastEarningsConsensusDates(ctx context.Context, source string, securityIDs []uint64) (map[uint64]string, error) {
	parsed, err := validateDomainSource(source)
	if err != nil {
		return nil, err
	}
	if len(securityIDs) == 0 {
		return nil, NewValidationError("security_ids is required")
	}
	return s.Dao.LastEarningsConsensusDates(ctx, parsed, securityIDs)
}
