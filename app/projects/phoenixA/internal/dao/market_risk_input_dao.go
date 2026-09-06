package dao

import (
	"context"
	"fmt"

	pg "github.com/grand-thief-cash/chaos/app/infra/go/application/components/postgresgorm"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
	"gorm.io/gorm"
)

type MarketRiskInputDao struct {
	*core.BaseComponent
	GormComp *pg.PostgresGormComponent `infra:"dep:postgres_gorm"`
	db       *gorm.DB
	dsName   string
}

func NewMarketRiskInputDao(dsName string) *MarketRiskInputDao {
	return &MarketRiskInputDao{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_DAO_MARKET_RISK_INPUT),
		dsName:        dsName,
	}
}

func (d *MarketRiskInputDao) Start(ctx context.Context) error {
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

func (d *MarketRiskInputDao) Stop(ctx context.Context) error {
	return d.BaseComponent.Stop(ctx)
}

// QueryZhAMarketBreadth performs one bounded database query rather than one
// request per security. It excludes Beijing Stock Exchange explicitly and uses
// list/delist dates for the historical point-in-time universe; current status
// is deliberately not projected backward onto old dates.
func (d *MarketRiskInputDao) QueryZhAMarketBreadth(
	ctx context.Context,
	asOfDate string,
	lookbackDays int,
) ([]*model.ZhAMarketBreadthRow, error) {
	var rows []*model.ZhAMarketBreadthRow
	err := d.db.WithContext(ctx).Raw(zhAMarketBreadthSQL, asOfDate, lookbackDays).Scan(&rows).Error
	return rows, err
}

const zhAMarketBreadthSQL = `
WITH effective AS (
    SELECT MAX(b.trade_date)::date AS trade_date
    FROM ods.bars_stock_zh_a_daily_nf b
    JOIN ods.security_registry s ON s.id = b.security_id
    WHERE b.trade_date <= COALESCE(NULLIF(?, '')::date, CURRENT_DATE)
      AND s.asset_type = 'stock'
      AND s.market = 'zh_a'
      AND s.exchange IN ('SH', 'SZ')
),
target_dates AS (
    SELECT DISTINCT b.trade_date::date AS trade_date
    FROM ods.bars_stock_zh_a_daily_nf b
    JOIN ods.security_registry s ON s.id = b.security_id
    CROSS JOIN effective e
    WHERE e.trade_date IS NOT NULL
      AND b.trade_date <= e.trade_date
      AND s.asset_type = 'stock'
      AND s.market = 'zh_a'
      AND s.exchange IN ('SH', 'SZ')
    ORDER BY trade_date DESC
    LIMIT ?
),
bounds AS (
    SELECT MIN(trade_date) - INTERVAL '120 days' AS history_start,
           MAX(trade_date) AS effective_end
    FROM target_dates
),
base AS (
    SELECT b.security_id,
           b.trade_date::date AS trade_date,
           b.high::double precision AS high,
           b.low::double precision AS low,
           b.close::double precision AS close,
           b.amount::double precision AS amount,
           COALESCE(
               b.pct_chg::double precision / 100.0,
               CASE
                   WHEN b.preclose IS NOT NULL AND b.preclose > 0
                   THEN b.close::double precision / b.preclose::double precision - 1.0
               END
           ) AS return_1d,
           AVG(b.close::double precision) OVER (
               PARTITION BY b.security_id ORDER BY b.trade_date
               ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
           ) AS ma20,
           COUNT(b.close) OVER (
               PARTITION BY b.security_id ORDER BY b.trade_date
               ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
           ) AS ma20_observations,
           AVG(b.close::double precision) OVER (
               PARTITION BY b.security_id ORDER BY b.trade_date
               ROWS BETWEEN 59 PRECEDING AND CURRENT ROW
           ) AS ma60,
           COUNT(b.close) OVER (
               PARTITION BY b.security_id ORDER BY b.trade_date
               ROWS BETWEEN 59 PRECEDING AND CURRENT ROW
           ) AS ma60_observations,
           MAX(b.high::double precision) OVER (
               PARTITION BY b.security_id ORDER BY b.trade_date
               ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
           ) AS high20,
           MIN(b.low::double precision) OVER (
               PARTITION BY b.security_id ORDER BY b.trade_date
               ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
           ) AS low20,
           COUNT(b.high) OVER (
               PARTITION BY b.security_id ORDER BY b.trade_date
               ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
           ) AS high_low_20_observations
    FROM ods.bars_stock_zh_a_daily_nf b
    JOIN ods.security_registry s ON s.id = b.security_id
    CROSS JOIN bounds bounds
    WHERE bounds.history_start IS NOT NULL
      AND b.trade_date >= bounds.history_start
      AND b.trade_date <= bounds.effective_end
      AND s.asset_type = 'stock'
      AND s.market = 'zh_a'
      AND s.exchange IN ('SH', 'SZ')
      AND (s.list_date IS NULL OR s.list_date <= b.trade_date)
      AND (s.delist_date IS NULL OR s.delist_date >= b.trade_date)
),
market_daily AS (
    SELECT trade_date, AVG(return_1d) AS market_return
    FROM base
    WHERE return_1d IS NOT NULL
    GROUP BY trade_date
),
with_correlation AS (
    SELECT base.*,
           CORR(base.return_1d, market_daily.market_return) OVER (
               PARTITION BY base.security_id ORDER BY base.trade_date
               ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
           ) AS market_correlation_20d,
           COUNT(base.return_1d) OVER (
               PARTITION BY base.security_id ORDER BY base.trade_date
               ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
           ) AS correlation_observations
    FROM base
    JOIN market_daily USING (trade_date)
),
eligible_counts AS (
    SELECT target_dates.trade_date, COUNT(*)::bigint AS eligible_security_count
    FROM target_dates
    JOIN ods.security_registry s
      ON s.asset_type = 'stock'
     AND s.market = 'zh_a'
     AND s.exchange IN ('SH', 'SZ')
     AND (s.list_date IS NULL OR s.list_date <= target_dates.trade_date)
     AND (s.delist_date IS NULL OR s.delist_date >= target_dates.trade_date)
    GROUP BY target_dates.trade_date
)
SELECT data.trade_date::text AS trade_date,
       eligible_counts.eligible_security_count,
       COUNT(*)::bigint AS observed_security_count,
       COUNT(data.return_1d)::bigint AS return_observation_count,
       COUNT(*) FILTER (WHERE data.ma20_observations >= 20)::bigint AS ma20_observation_count,
       COUNT(*) FILTER (WHERE data.ma60_observations >= 60)::bigint AS ma60_observation_count,
       COUNT(*) FILTER (WHERE data.high_low_20_observations >= 20)::bigint AS high_low_20_observation_count,
       COUNT(*)::double precision / NULLIF(eligible_counts.eligible_security_count, 0) AS coverage_ratio,
       COUNT(*) FILTER (WHERE data.return_1d > 0)::bigint AS advance_count,
       COUNT(*) FILTER (WHERE data.return_1d < 0)::bigint AS decline_count,
       COUNT(*) FILTER (WHERE data.return_1d = 0)::bigint AS flat_count,
       COUNT(*) FILTER (WHERE data.return_1d > 0)::double precision /
           NULLIF(COUNT(data.return_1d), 0) AS advance_ratio,
       COUNT(*) FILTER (WHERE data.ma20_observations >= 20 AND data.close > data.ma20)::bigint AS above_ma20_count,
       COUNT(*) FILTER (WHERE data.ma20_observations >= 20 AND data.close > data.ma20)::double precision /
           NULLIF(COUNT(*) FILTER (WHERE data.ma20_observations >= 20), 0) AS above_ma20_ratio,
       COUNT(*) FILTER (WHERE data.ma60_observations >= 60 AND data.close > data.ma60)::bigint AS above_ma60_count,
       COUNT(*) FILTER (WHERE data.ma60_observations >= 60 AND data.close > data.ma60)::double precision /
           NULLIF(COUNT(*) FILTER (WHERE data.ma60_observations >= 60), 0) AS above_ma60_ratio,
       COUNT(*) FILTER (WHERE data.high_low_20_observations >= 20 AND data.high >= data.high20)::bigint AS new_high_20_count,
       COUNT(*) FILTER (WHERE data.high_low_20_observations >= 20 AND data.high >= data.high20)::double precision /
           NULLIF(COUNT(*) FILTER (WHERE data.high_low_20_observations >= 20), 0) AS new_high_20_ratio,
       COUNT(*) FILTER (WHERE data.high_low_20_observations >= 20 AND data.low <= data.low20)::bigint AS new_low_20_count,
       COUNT(*) FILTER (WHERE data.high_low_20_observations >= 20 AND data.low <= data.low20)::double precision /
           NULLIF(COUNT(*) FILTER (WHERE data.high_low_20_observations >= 20), 0) AS new_low_20_ratio,
       SUM(data.amount)::double precision AS total_amount,
       PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY data.return_1d) AS median_return,
       STDDEV_SAMP(data.return_1d) AS return_dispersion,
       AVG(data.market_correlation_20d) FILTER (WHERE data.correlation_observations >= 15) AS mean_market_correlation_20d,
       COUNT(data.market_correlation_20d) FILTER (WHERE data.correlation_observations >= 15) AS correlation_observation_count
FROM with_correlation data
JOIN target_dates USING (trade_date)
JOIN eligible_counts USING (trade_date)
GROUP BY data.trade_date, eligible_counts.eligible_security_count
ORDER BY data.trade_date ASC
`
