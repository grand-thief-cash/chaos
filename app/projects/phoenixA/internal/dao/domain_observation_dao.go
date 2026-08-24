package dao

import (
	"context"
	"fmt"

	pg "github.com/grand-thief-cash/chaos/app/infra/go/application/components/postgresgorm"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

type DomainObservationDao struct {
	*core.BaseComponent
	GormComp *pg.PostgresGormComponent `infra:"dep:postgres_gorm"`
	db       *gorm.DB
	dsName   string
}

func NewDomainObservationDao(dsName string) *DomainObservationDao {
	return &DomainObservationDao{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_DAO_DOMAIN_OBSERVATION),
		dsName:        dsName,
	}
}

func (d *DomainObservationDao) Start(ctx context.Context) error {
	if err := d.BaseComponent.Start(ctx); err != nil {
		return err
	}
	db, err := d.GormComp.GetDB(d.dsName)
	if err != nil {
		return fmt.Errorf("get gorm db %s failed: %w", d.dsName, err)
	}
	d.db = db
	return nil
}

func (d *DomainObservationDao) Stop(ctx context.Context) error {
	return d.BaseComponent.Stop(ctx)
}

func (d *DomainObservationDao) ListDataSources(ctx context.Context) ([]*model.DataSourceRegistry, error) {
	var rows []*model.DataSourceRegistry
	err := d.db.WithContext(ctx).Where("enabled = TRUE").Order("source_id ASC").Find(&rows).Error
	return rows, err
}

func (d *DomainObservationDao) ListMacroSeries(ctx context.Context) ([]*model.MacroSeriesRegistry, error) {
	var rows []*model.MacroSeriesRegistry
	err := d.db.WithContext(ctx).Where("enabled = TRUE").Order("series_id ASC").Find(&rows).Error
	return rows, err
}

func (d *DomainObservationDao) BatchUpsertMacroIndicators(ctx context.Context, rows []*model.MacroIndicatorDaily) error {
	if len(rows) == 0 {
		return nil
	}
	return d.db.WithContext(ctx).Clauses(clause.OnConflict{
		Columns:   []clause.Column{{Name: "series_id"}, {Name: "observation_date"}, {Name: "source"}},
		DoUpdates: clause.AssignmentColumns([]string{"value", "extra_json"}),
	}).CreateInBatches(rows, 500).Error
}

func (d *DomainObservationDao) QueryMacroIndicators(ctx context.Context, source bizConsts.SourceCode, f *model.DomainDateFilters, limit, offset int) ([]*model.MacroIndicatorDaily, error) {
	var rows []*model.MacroIndicatorDaily
	q := d.db.WithContext(ctx).Model(&model.MacroIndicatorDaily{}).Where("source = ?", source)
	if f != nil {
		if f.StartDate != "" {
			q = q.Where("observation_date >= ?", f.StartDate)
		}
		if f.EndDate != "" {
			q = q.Where("observation_date <= ?", f.EndDate)
		}
		if len(f.SeriesIDs) > 0 {
			q = q.Where("series_id IN ?", f.SeriesIDs)
		}
	}
	q = q.Order("series_id ASC").Order("observation_date ASC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if offset > 0 {
		q = q.Offset(offset)
	}
	err := q.Find(&rows).Error
	return rows, err
}

type seriesLastUpdate struct {
	SeriesID   int16  `gorm:"column:series_id"`
	LastUpdate string `gorm:"column:last_update"`
}

func (d *DomainObservationDao) LastMacroIndicatorDates(ctx context.Context, source bizConsts.SourceCode, seriesIDs []int16) (map[int16]string, error) {
	var rows []seriesLastUpdate
	q := d.db.WithContext(ctx).Model(&model.MacroIndicatorDaily{}).
		Select("series_id, MAX(observation_date)::text AS last_update").
		Where("source = ?", source).Group("series_id")
	if len(seriesIDs) > 0 {
		q = q.Where("series_id IN ?", seriesIDs)
	}
	if err := q.Scan(&rows).Error; err != nil {
		return nil, err
	}
	result := make(map[int16]string, len(rows))
	for _, row := range rows {
		result[row.SeriesID] = row.LastUpdate
	}
	return result, nil
}

func (d *DomainObservationDao) ListIndustrySeries(ctx context.Context) ([]*model.IndustrySeriesRegistry, error) {
	var rows []*model.IndustrySeriesRegistry
	err := d.db.WithContext(ctx).Where("enabled = TRUE").Order("series_id ASC").Find(&rows).Error
	return rows, err
}

func (d *DomainObservationDao) BatchUpsertIndustryIndicators(ctx context.Context, rows []*model.IndustryIndicatorObservation) error {
	if len(rows) == 0 {
		return nil
	}
	return d.db.WithContext(ctx).Clauses(clause.OnConflict{
		Columns:   []clause.Column{{Name: "series_id"}, {Name: "observation_date"}, {Name: "source"}},
		DoUpdates: clause.AssignmentColumns([]string{"value", "extra_json"}),
	}).CreateInBatches(rows, 500).Error
}

func (d *DomainObservationDao) QueryIndustryIndicators(ctx context.Context, source bizConsts.SourceCode, f *model.DomainDateFilters, limit, offset int) ([]*model.IndustryIndicatorObservation, error) {
	var rows []*model.IndustryIndicatorObservation
	q := d.db.WithContext(ctx).Model(&model.IndustryIndicatorObservation{}).Where("source = ?", source)
	if f != nil {
		if f.StartDate != "" {
			q = q.Where("observation_date >= ?", f.StartDate)
		}
		if f.EndDate != "" {
			q = q.Where("observation_date <= ?", f.EndDate)
		}
		if len(f.SeriesIDs) > 0 {
			q = q.Where("series_id IN ?", f.SeriesIDs)
		}
	}
	q = q.Order("series_id ASC").Order("observation_date ASC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if offset > 0 {
		q = q.Offset(offset)
	}
	err := q.Find(&rows).Error
	return rows, err
}

func (d *DomainObservationDao) LastIndustryIndicatorDates(ctx context.Context, source bizConsts.SourceCode, seriesIDs []int16) (map[int16]string, error) {
	var rows []seriesLastUpdate
	q := d.db.WithContext(ctx).Model(&model.IndustryIndicatorObservation{}).
		Select("series_id, MAX(observation_date)::text AS last_update").
		Where("source = ?", source).Group("series_id")
	if len(seriesIDs) > 0 {
		q = q.Where("series_id IN ?", seriesIDs)
	}
	if err := q.Scan(&rows).Error; err != nil {
		return nil, err
	}
	result := make(map[int16]string, len(rows))
	for _, row := range rows {
		result[row.SeriesID] = row.LastUpdate
	}
	return result, nil
}

func (d *DomainObservationDao) ListCommoditySpots(ctx context.Context) ([]*model.CommoditySpotRegistry, error) {
	var rows []*model.CommoditySpotRegistry
	err := d.db.WithContext(ctx).Where("enabled = TRUE").Order("spot_id ASC").Find(&rows).Error
	return rows, err
}

func (d *DomainObservationDao) BatchUpsertCommoditySpots(ctx context.Context, rows []*model.CommoditySpotDaily) error {
	if len(rows) == 0 {
		return nil
	}
	return d.db.WithContext(ctx).Clauses(clause.OnConflict{
		Columns:   []clause.Column{{Name: "spot_id"}, {Name: "quote_date"}, {Name: "source"}},
		DoUpdates: clause.AssignmentColumns([]string{"price", "extra_json"}),
	}).CreateInBatches(rows, 500).Error
}

func (d *DomainObservationDao) QueryCommoditySpots(ctx context.Context, source bizConsts.SourceCode, f *model.DomainDateFilters, limit, offset int) ([]*model.CommoditySpotDaily, error) {
	var rows []*model.CommoditySpotDaily
	q := d.db.WithContext(ctx).Model(&model.CommoditySpotDaily{}).Where("source = ?", source)
	if f != nil {
		if f.StartDate != "" {
			q = q.Where("quote_date >= ?", f.StartDate)
		}
		if f.EndDate != "" {
			q = q.Where("quote_date <= ?", f.EndDate)
		}
		if len(f.SpotIDs) > 0 {
			q = q.Where("spot_id IN ?", f.SpotIDs)
		}
	}
	q = q.Order("spot_id ASC").Order("quote_date ASC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if offset > 0 {
		q = q.Offset(offset)
	}
	err := q.Find(&rows).Error
	return rows, err
}

type spotLastUpdate struct {
	SpotID     int16  `gorm:"column:spot_id"`
	LastUpdate string `gorm:"column:last_update"`
}

func (d *DomainObservationDao) LastCommoditySpotDates(ctx context.Context, source bizConsts.SourceCode, spotIDs []int16) (map[int16]string, error) {
	var rows []spotLastUpdate
	q := d.db.WithContext(ctx).Model(&model.CommoditySpotDaily{}).
		Select("spot_id, MAX(quote_date)::text AS last_update").
		Where("source = ?", source).Group("spot_id")
	if len(spotIDs) > 0 {
		q = q.Where("spot_id IN ?", spotIDs)
	}
	if err := q.Scan(&rows).Error; err != nil {
		return nil, err
	}
	result := make(map[int16]string, len(rows))
	for _, row := range rows {
		result[row.SpotID] = row.LastUpdate
	}
	return result, nil
}

func (d *DomainObservationDao) BatchUpsertSecurityValuations(ctx context.Context, rows []*model.SecurityValuationDaily) error {
	if len(rows) == 0 {
		return nil
	}
	return d.db.WithContext(ctx).Clauses(clause.OnConflict{
		Columns: []clause.Column{{Name: "security_id"}, {Name: "trade_date"}, {Name: "source"}},
		DoUpdates: clause.AssignmentColumns([]string{
			"close", "pct_change", "market_cap", "float_market_cap", "total_shares", "float_shares",
			"pe_ttm", "pe_static", "pb", "peg", "pcf", "ps", "extra_json",
		}),
	}).CreateInBatches(rows, 500).Error
}

func (d *DomainObservationDao) QuerySecurityValuations(ctx context.Context, source bizConsts.SourceCode, f *model.DomainDateFilters, limit, offset int) ([]*model.SecurityValuationDaily, error) {
	var rows []*model.SecurityValuationDaily
	q := d.db.WithContext(ctx).Model(&model.SecurityValuationDaily{}).Where("source = ?", source)
	if f != nil {
		q = applyDateRange(q, f.StartDate, f.EndDate)
		if len(f.SecurityIDs) > 0 {
			q = q.Where("security_id IN ?", f.SecurityIDs)
		}
	}
	err := finishDailyDataQuery(q.Order("security_id ASC"), limit, offset).Find(&rows).Error
	return rows, err
}

type securityLastUpdate struct {
	SecurityID uint64 `gorm:"column:security_id"`
	LastUpdate string `gorm:"column:last_update"`
}

func (d *DomainObservationDao) LastSecurityValuationDates(ctx context.Context, source bizConsts.SourceCode, securityIDs []uint64) (map[uint64]string, error) {
	var rows []securityLastUpdate
	q := d.db.WithContext(ctx).Model(&model.SecurityValuationDaily{}).
		Select("security_id, MAX(trade_date)::text AS last_update").
		Where("source = ?", source).Group("security_id")
	if len(securityIDs) > 0 {
		q = q.Where("security_id IN ?", securityIDs)
	}
	if err := q.Scan(&rows).Error; err != nil {
		return nil, err
	}
	result := make(map[uint64]string, len(rows))
	for _, row := range rows {
		result[row.SecurityID] = row.LastUpdate
	}
	return result, nil
}

func (d *DomainObservationDao) BatchUpsertEarningsConsensus(ctx context.Context, rows []*model.EarningsConsensusSnapshot) error {
	if len(rows) == 0 {
		return nil
	}
	return d.db.WithContext(ctx).Clauses(clause.OnConflict{
		Columns: []clause.Column{{Name: "security_id"}, {Name: "as_of_date"}, {Name: "fiscal_year"}, {Name: "source"}},
		DoUpdates: clause.AssignmentColumns([]string{
			"eps_mean", "eps_low", "eps_high", "eps_q25", "eps_median", "eps_q75",
			"institution_count", "industry_mean", "bvps_mean", "roe_mean", "cfps_mean",
			"net_profit_mean", "revenue_mean", "report_count", "rating_counts_json",
			"latest_report_date", "extra_json",
		}),
	}).CreateInBatches(rows, 500).Error
}

func (d *DomainObservationDao) QueryEarningsConsensus(ctx context.Context, source bizConsts.SourceCode, f *model.DomainDateFilters, limit, offset int) ([]*model.EarningsConsensusSnapshot, error) {
	var rows []*model.EarningsConsensusSnapshot
	q := d.db.WithContext(ctx).Model(&model.EarningsConsensusSnapshot{}).Where("source = ?", source)
	if f != nil {
		if f.StartDate != "" {
			q = q.Where("as_of_date >= ?", f.StartDate)
		}
		if f.EndDate != "" {
			q = q.Where("as_of_date <= ?", f.EndDate)
		}
		if len(f.SecurityIDs) > 0 {
			q = q.Where("security_id IN ?", f.SecurityIDs)
		}
	}
	q = q.Order("security_id ASC").Order("as_of_date ASC").Order("fiscal_year ASC")
	if limit > 0 {
		q = q.Limit(limit)
	}
	if offset > 0 {
		q = q.Offset(offset)
	}
	err := q.Find(&rows).Error
	return rows, err
}

func (d *DomainObservationDao) LastEarningsConsensusDates(ctx context.Context, source bizConsts.SourceCode, securityIDs []uint64) (map[uint64]string, error) {
	var rows []securityLastUpdate
	q := d.db.WithContext(ctx).Model(&model.EarningsConsensusSnapshot{}).
		Select("security_id, MAX(as_of_date)::text AS last_update").
		Where("source = ?", source).Group("security_id")
	if len(securityIDs) > 0 {
		q = q.Where("security_id IN ?", securityIDs)
	}
	if err := q.Scan(&rows).Error; err != nil {
		return nil, err
	}
	result := make(map[uint64]string, len(rows))
	for _, row := range rows {
		result[row.SecurityID] = row.LastUpdate
	}
	return result, nil
}
