SELECT jsonb_build_object(
    'kind', 'a_registry',
    'active_count', COUNT(*),
    'exchange_count', COUNT(DISTINCT exchange),
    'natural_key_duplicates', COUNT(*) - COUNT(DISTINCT (exchange, asset_type, symbol)),
    'invalid_identity_count', COUNT(*) FILTER (
        WHERE exchange NOT IN ('SH', 'SZ') OR symbol !~ '^[0-9]{6}$'
    )
)::text
FROM ods.security_registry
WHERE market = 'zh_a' AND asset_type = 'stock' AND status = 'active'
  AND exchange IN ('SH', 'SZ');

SELECT jsonb_build_object(
    'kind', 'a_stock_daily',
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT security_id),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date),
    'latest_security_count', (
        SELECT COUNT(DISTINCT security_id)
        FROM ods.bars_stock_zh_a_daily_nf
        WHERE trade_date = (SELECT MAX(trade_date) FROM ods.bars_stock_zh_a_daily_nf)
    ),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL
           OR open < 0 OR high < 0 OR low < 0 OR close < 0
           OR high + GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                < GREATEST(open, close, low)
           OR low - GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                > LEAST(open, close, high)
    )
)::text
FROM ods.bars_stock_zh_a_daily_nf;

SELECT jsonb_build_object(
    'kind', 'a_stock_extension',
    'base_count', (SELECT COUNT(*) FROM ods.bars_stock_zh_a_daily_nf),
    'extension_count', (SELECT COUNT(*) FROM ods.bars_ext_baostock_stock_zh_a_daily)
)::text;

SELECT jsonb_build_object(
    'kind', 'a_index',
    'symbol', r.symbol,
    'name', r.name,
    'row_count', COUNT(*),
    'min_date', MIN(b.trade_date),
    'max_date', MAX(b.trade_date),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL
           OR b.high + GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                < GREATEST(b.open, b.close, b.low)
           OR b.low - GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                > LEAST(b.open, b.close, b.high)
    )
)::text
FROM ods.bars_index_zh_a_daily_nf b
JOIN ods.security_registry r ON r.id = b.security_id
GROUP BY r.symbol, r.name
ORDER BY r.symbol;

SELECT jsonb_build_object(
    'kind', 'adjust_factor',
    'row_count', COUNT(a.*),
    'security_count', COUNT(DISTINCT a.security_id),
    'active_security_count', COUNT(DISTINCT r.id),
    'min_date', MIN(NULLIF(a.divid_operate_date, '')),
    'max_date', MAX(NULLIF(a.divid_operate_date, '')),
    'invalid_factor_count', COUNT(a.*) FILTER (
        WHERE a.fore_adjust_factor IS NULL OR a.back_adjust_factor IS NULL OR a.adjust_factor IS NULL
           OR a.fore_adjust_factor <= 0 OR a.back_adjust_factor <= 0 OR a.adjust_factor <= 0
    ),
    'missing_active_count', COUNT(DISTINCT r.id) FILTER (WHERE a.security_id IS NULL)
)::text
FROM ods.security_registry r
LEFT JOIN ods.adjust_factor a ON a.security_id = r.id
WHERE r.market = 'zh_a' AND r.asset_type = 'stock' AND r.status = 'active'
  AND r.exchange IN ('SH', 'SZ');

SELECT jsonb_build_object(
    'kind', 'adjust_factor_missing',
    'exchange', r.exchange,
    'symbol', r.symbol,
    'name', r.name,
    'list_date', r.list_date
)::text
FROM ods.security_registry r
LEFT JOIN ods.adjust_factor a ON a.security_id = r.id
WHERE r.market = 'zh_a' AND r.asset_type = 'stock' AND r.status = 'active'
  AND r.exchange IN ('SH', 'SZ') AND a.security_id IS NULL
ORDER BY r.exchange, r.symbol
LIMIT 100;

SELECT jsonb_build_object(
    'kind', 'industry_taxonomy',
    'level', level,
    'category_count', COUNT(*)
)::text
FROM ods.taxonomy_category
WHERE taxonomy = 'swhy'
GROUP BY level
ORDER BY level;

SELECT jsonb_build_object(
    'kind', 'industry_constituent',
    'row_count', COUNT(*),
    'category_count', COUNT(DISTINCT category_id),
    'security_count', COUNT(DISTINCT security_id)
)::text
FROM ods.industry_constituent;

SELECT jsonb_build_object(
    'kind', 'industry_daily',
    'row_count', COUNT(*),
    'category_count', COUNT(DISTINCT category_id),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date),
    'latest_category_count', (
        SELECT COUNT(DISTINCT category_id)
        FROM ods.industry_daily
        WHERE trade_date = (SELECT MAX(trade_date) FROM ods.industry_daily)
    ),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL
           OR open < 0 OR high < 0 OR low < 0 OR close < 0
           OR high + GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                < GREATEST(open, close, low)
           OR low - GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                > LEAST(open, close, high)
    )
)::text
FROM ods.industry_daily;

SELECT jsonb_build_object(
    'kind', 'industry_weight',
    'row_count', COUNT(*),
    'category_count', COUNT(DISTINCT w.category_id),
    'level1_category_count', COUNT(DISTINCT w.category_id) FILTER (WHERE c.level = 1),
    'security_count', COUNT(DISTINCT w.security_id),
    'min_date', MIN(w.trade_date),
    'max_date', MAX(w.trade_date),
    'latest_category_count', COUNT(DISTINCT w.category_id) FILTER (
        WHERE w.trade_date = (SELECT MAX(trade_date) FROM ods.industry_weight)
    ),
    'latest_level1_category_count', COUNT(DISTINCT w.category_id) FILTER (
        WHERE c.level = 1 AND w.trade_date = (SELECT MAX(trade_date) FROM ods.industry_weight)
    ),
    'invalid_weight_count', COUNT(*) FILTER (WHERE w.weight IS NULL OR w.weight < 0 OR w.weight > 100)
)::text
FROM ods.industry_weight w
JOIN ods.taxonomy_category c ON c.id = w.category_id;

SELECT jsonb_build_object(
    'kind', 'industry_weight_category',
    'code', c.code,
    'name', c.name,
    'level', c.level,
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT w.security_id),
    'min_date', MIN(w.trade_date),
    'max_date', MAX(w.trade_date)
)::text
FROM ods.industry_weight w
JOIN ods.taxonomy_category c ON c.id = w.category_id
GROUP BY c.code, c.name, c.level
ORDER BY c.code;

SELECT jsonb_build_object(
    'kind', 'global_index',
    'symbol', r.symbol,
    'name', r.name,
    'row_count', COUNT(*),
    'min_date', MIN(b.trade_date),
    'max_date', MAX(b.trade_date),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL
           OR b.open < 0 OR b.high < 0 OR b.low < 0 OR b.close < 0
           OR b.high + GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                < GREATEST(b.open, b.close, b.low)
           OR b.low - GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                > LEAST(b.open, b.close, b.high)
    )
)::text
FROM ods.bars_index_global_daily_nf b
JOIN ods.security_registry r ON r.id = b.security_id
GROUP BY r.symbol, r.name
ORDER BY r.symbol;

SELECT jsonb_build_object(
    'kind', 'global_fx',
    'symbol', r.symbol,
    'name', r.name,
    'row_count', COUNT(*),
    'min_date', MIN(b.trade_date),
    'max_date', MAX(b.trade_date),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL
           OR b.open < 0 OR b.high < 0 OR b.low < 0 OR b.close < 0
           OR b.high + GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                < GREATEST(b.open, b.close, b.low)
           OR b.low - GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                > LEAST(b.open, b.close, b.high)
    )
)::text
FROM ods.bars_fx_global_daily_nf b
JOIN ods.security_registry r ON r.id = b.security_id
GROUP BY r.symbol, r.name
ORDER BY r.symbol;

SELECT jsonb_build_object(
    'kind', 'global_futures',
    'symbol', r.symbol,
    'name', r.name,
    'row_count', COUNT(*),
    'min_date', MIN(b.trade_date),
    'max_date', MAX(b.trade_date),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL
           OR b.high + GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                < GREATEST(b.open, b.close, b.low)
           OR b.low - GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
                > LEAST(b.open, b.close, b.high)
    )
)::text
FROM ods.bars_futures_global_daily_nf b
JOIN ods.security_registry r ON r.id = b.security_id
GROUP BY r.symbol, r.name
ORDER BY r.symbol;

SELECT jsonb_build_object(
    'kind', 'ohlc_anomaly_sample',
    'dataset', 'global_fx',
    'symbol', r.symbol,
    'trade_date', b.trade_date,
    'open', b.open,
    'high', b.high,
    'low', b.low,
    'close', b.close
)::text
FROM ods.bars_fx_global_daily_nf b
JOIN ods.security_registry r ON r.id = b.security_id
WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL
   OR b.open < 0 OR b.high < 0 OR b.low < 0 OR b.close < 0
   OR b.high + GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
        < GREATEST(b.open, b.close, b.low)
   OR b.low - GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
        > LEAST(b.open, b.close, b.high)
ORDER BY b.trade_date, r.symbol
LIMIT 20;

SELECT jsonb_build_object(
    'kind', 'ohlc_anomaly_sample',
    'dataset', 'global_futures',
    'symbol', r.symbol,
    'trade_date', b.trade_date,
    'open', b.open,
    'high', b.high,
    'low', b.low,
    'close', b.close
)::text
FROM ods.bars_futures_global_daily_nf b
JOIN ods.security_registry r ON r.id = b.security_id
WHERE b.open IS NULL OR b.high IS NULL OR b.low IS NULL OR b.close IS NULL
   OR b.high + GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
        < GREATEST(b.open, b.close, b.low)
   OR b.low - GREATEST(ABS(b.open), ABS(b.high), ABS(b.low), ABS(b.close), 1) * 0.000001
        > LEAST(b.open, b.close, b.high)
ORDER BY b.trade_date, r.symbol
LIMIT 20;

SELECT jsonb_build_object(
    'kind', 'market_stock',
    'market', 'us',
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT security_id),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE close IS NULL OR close < 0
           OR (open IS NOT NULL AND open < 0)
           OR (high IS NOT NULL AND high < 0)
           OR (low IS NOT NULL AND low < 0)
           OR (
                open IS NOT NULL AND high IS NOT NULL AND low IS NOT NULL
                AND (
                    high + GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                        < GREATEST(open, close, low)
                    OR low - GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                        > LEAST(open, close, high)
                )
           )
    ),
    'partial_ohlc_count', COUNT(*) FILTER (
        WHERE close IS NOT NULL AND (open IS NULL OR high IS NULL OR low IS NULL)
    )
)::text
FROM ods.bars_stock_us_daily_nf;

SELECT jsonb_build_object(
    'kind', 'market_stock',
    'market', 'hk',
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT security_id),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL
           OR open < 0 OR high < 0 OR low < 0 OR close < 0
           OR high + GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                < GREATEST(open, close, low)
           OR low - GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                > LEAST(open, close, high)
    )
)::text
FROM ods.bars_stock_hk_daily_nf;

SELECT jsonb_build_object(
    'kind', 'domestic_stress',
    'dataset', 'margin_summary',
    'row_count', COUNT(*),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date)
)::text
FROM ods.margin_summary_daily;

SELECT jsonb_build_object(
    'kind', 'domestic_stress',
    'dataset', 'hsgt',
    'row_count', COUNT(*),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date)
)::text
FROM ods.hsgt_daily;

SELECT jsonb_build_object(
    'kind', 'qvix',
    'symbol', symbol,
    'row_count', COUNT(*),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date),
    'invalid_ohlc_count', COUNT(*) FILTER (
        WHERE close IS NULL OR close < 0
           OR (open IS NOT NULL AND open < 0)
           OR (high IS NOT NULL AND high < 0)
           OR (low IS NOT NULL AND low < 0)
           OR (
                open IS NOT NULL AND high IS NOT NULL AND low IS NOT NULL
                AND (
                    high + GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                        < GREATEST(open, close, low)
                    OR low - GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                        > LEAST(open, close, high)
                )
           )
    ),
    'partial_ohlc_count', COUNT(*) FILTER (
        WHERE close IS NOT NULL AND (open IS NULL OR high IS NULL OR low IS NULL)
    )
)::text
FROM ods.option_qvix_daily
GROUP BY symbol
ORDER BY symbol;

SELECT jsonb_build_object(
    'kind', 'ohlc_anomaly_sample',
    'dataset', 'qvix',
    'symbol', symbol,
    'trade_date', trade_date,
    'open', open,
    'high', high,
    'low', low,
    'close', close
)::text
FROM ods.option_qvix_daily
WHERE close IS NULL OR close < 0
   OR (open IS NOT NULL AND open < 0)
   OR (high IS NOT NULL AND high < 0)
   OR (low IS NOT NULL AND low < 0)
   OR (
        open IS NOT NULL AND high IS NOT NULL AND low IS NOT NULL
        AND (
            high + GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                < GREATEST(open, close, low)
            OR low - GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                > LEAST(open, close, high)
        )
   )
ORDER BY trade_date, symbol
LIMIT 20;

SELECT jsonb_build_object(
    'kind', 'option_stats',
    'exchange', exchange,
    'row_count', COUNT(*),
    'trade_date_count', COUNT(DISTINCT trade_date),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date)
)::text
FROM ods.option_daily_stats
GROUP BY exchange
ORDER BY exchange;

SELECT jsonb_build_object(
    'kind', 'cffex_option',
    'product_code', product_code,
    'row_count', COUNT(*),
    'contract_count', COUNT(DISTINCT contract_code),
    'trade_date_count', COUNT(DISTINCT trade_date),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date),
    'invalid_traded_ohlc_count', COUNT(*) FILTER (
        WHERE volume > 0 AND (
            open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL
            OR open < 0 OR high < 0 OR low < 0 OR close < 0
            OR high + GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                 < GREATEST(open, close, low)
            OR low - GREATEST(ABS(open), ABS(high), ABS(low), ABS(close), 1) * 0.000001
                 > LEAST(open, close, high)
        )
    )
)::text
FROM ods.cffex_index_option_daily
GROUP BY product_code
ORDER BY product_code;

SELECT jsonb_build_object(
    'kind', 'financial_statement',
    'statement_type', statement_type,
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT security_id),
    'min_period', MIN(reporting_period),
    'max_period', MAX(reporting_period),
    'last_written_at', MAX(updated_at)
)::text
FROM ods.financial_statement
GROUP BY statement_type
ORDER BY statement_type;

SELECT jsonb_build_object(
    'kind', 'corporate_action',
    'action_type', action_type,
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT security_id),
    'min_period', MIN(report_period),
    'max_period', MAX(report_period),
    'last_written_at', MAX(updated_at)
)::text
FROM ods.corporate_action
GROUP BY action_type
ORDER BY action_type;

SELECT jsonb_build_object(
    'kind', 'long_hu_bang',
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT security_id),
    'min_date', MIN(trade_date),
    'max_date', MAX(trade_date)
)::text
FROM ods.long_hu_bang;

SELECT jsonb_build_object(
    'kind', 'security_event',
    'event_type', event_type,
    'row_count', COUNT(*),
    'security_count', COUNT(DISTINCT security_id),
    'min_date', MIN(event_date),
    'max_date', MAX(event_date)
)::text
FROM ods.security_event
GROUP BY event_type
ORDER BY event_type;

SELECT jsonb_build_object(
    'kind', 'macro',
    'series_code', r.series_code,
    'row_count', COUNT(d.series_id),
    'min_date', MIN(d.observation_date),
    'max_date', MAX(d.observation_date),
    'null_value_count', COUNT(*) FILTER (WHERE d.series_id IS NOT NULL AND d.value IS NULL)
)::text
FROM govern.macro_series_registry r
LEFT JOIN ods.macro_indicator_daily d ON d.series_id = r.series_id
WHERE r.series_code = ANY(ARRAY[
    'CN_GDP_YOY', 'CN_GOVT_2Y', 'CN_GOVT_5Y', 'CN_GOVT_10Y', 'CN_GOVT_30Y', 'CN_GOVT_10Y_2Y',
    'US_GDP_YOY', 'US_GOVT_2Y', 'US_GOVT_5Y', 'US_GOVT_10Y', 'US_GOVT_30Y', 'US_GOVT_10Y_2Y'
])
GROUP BY r.series_code
ORDER BY r.series_code;

SELECT jsonb_build_object(
    'kind', 'research_report_status',
    'status', status,
    'row_count', COUNT(*),
    'object_key_count', COUNT(DISTINCT pdf_object_key) FILTER (
        WHERE pdf_object_key IS NOT NULL AND pdf_object_key <> ''
    ),
    'min_publish_date', MIN(publish_date),
    'max_publish_date', MAX(publish_date)
)::text
FROM ods.research_report_download_record
GROUP BY status
ORDER BY status;
