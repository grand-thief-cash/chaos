-- Opportunity Discovery phase 1: raw macro, industry and commodity data.
-- Keep domains physically separate; derived scores and provider routing are out of scope.

INSERT INTO govern.data_source_registry (source_id, source_code, display_name)
VALUES
    (11, 'fred', 'FRED'),
    (12, 'sec',  'SEC'),
    (15, 'cninfo', '巨潮资讯网')
ON CONFLICT (source_id) DO UPDATE SET
    source_code = EXCLUDED.source_code,
    display_name = EXCLUDED.display_name,
    enabled = TRUE;

INSERT INTO govern.data_source_alias (alias_code, source_id)
VALUES ('fred', 11), ('sec', 12), ('cninfo', 15)
ON CONFLICT (alias_code) DO UPDATE SET source_id = EXCLUDED.source_id;

INSERT INTO govern.macro_series_registry (
    series_id, series_code, name_zh, category, country_code,
    tenor_months, unit, source_field
)
VALUES
    (13, 'CN_PMI_MANUFACTURING',       '中国制造业PMI',          'growth',    'CN', NULL, 'index',            '制造业-指数'),
    (14, 'CN_PMI_NON_MANUFACTURING',   '中国非制造业PMI',        'growth',    'CN', NULL, 'index',            '非制造业-指数'),
    (15, 'CN_INDUSTRIAL_PRODUCTION_YOY','中国规模以上工业增加值同比','growth',  'CN', NULL, 'percent',          '同比增长'),
    (16, 'CN_RETAIL_SALES_YOY',        '中国社会消费品零售总额同比','growth',  'CN', NULL, 'percent',          '同比增长'),
    (17, 'CN_FAI_YOY',                 '中国固定资产投资同比',    'growth',    'CN', NULL, 'percent',          '同比增长'),
    (18, 'CN_EXPORT_YOY',              '中国出口金额同比',        'growth',    'CN', NULL, 'percent',          '当月出口额-同比增长'),
    (19, 'CN_CPI_YOY',                 '中国CPI同比',             'inflation', 'CN', NULL, 'percent',          '全国-同比增长'),
    (20, 'CN_PPI_YOY',                 '中国PPI同比',             'inflation', 'CN', NULL, 'percent',          '当月同比增长'),
    (21, 'CN_M2_YOY',                  '中国M2同比',              'liquidity', 'CN', NULL, 'percent',          '货币和准货币(M2)-同比增长'),
    (22, 'CN_SOCIAL_FINANCING_FLOW',   '中国社会融资规模增量',    'liquidity', 'CN', NULL, '100_million_cny',  '社会融资规模增量'),
    (23, 'CN_NEW_RMB_LOANS',           '中国新增人民币贷款',      'liquidity', 'CN', NULL, '100_million_cny',  '当月'),
    (24, 'CN_SHIBOR_ON',               'Shibor隔夜',              'liquidity', 'CN', NULL, 'percent',          'O/N'),
    (25, 'CN_SHIBOR_1W',               'Shibor 1周',              'liquidity', 'CN', NULL, 'percent',          '1周'),
    (26, 'CN_SHIBOR_3M',               'Shibor 3月',              'liquidity', 'CN', NULL, 'percent',          '3月'),
    (27, 'CN_FDR007',                  '银银间FDR007',            'liquidity', 'CN', NULL, 'percent',          'FDR007'),
    (28, 'US_RETAIL_SALES',            '美国零售销售额',           'growth',    'US', NULL, 'million_usd',      'RSAFS'),
    (29, 'US_INDUSTRIAL_PRODUCTION',   '美国工业生产指数',         'growth',    'US', NULL, 'index',            'INDPRO')
ON CONFLICT (series_id) DO UPDATE SET
    series_code = EXCLUDED.series_code,
    name_zh = EXCLUDED.name_zh,
    category = EXCLUDED.category,
    country_code = EXCLUDED.country_code,
    tenor_months = EXCLUDED.tenor_months,
    unit = EXCLUDED.unit,
    source_field = EXCLUDED.source_field,
    enabled = TRUE;

CREATE TABLE IF NOT EXISTS govern.industry_series_registry (
    series_id       SMALLINT PRIMARY KEY,
    series_code     VARCHAR(48) NOT NULL UNIQUE,
    industry_code   VARCHAR(32) NOT NULL,
    name_zh         VARCHAR(96) NOT NULL,
    country_code    CHAR(2) NOT NULL,
    metric_type     VARCHAR(32) NOT NULL,
    unit            VARCHAR(32) NOT NULL,
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    extra_json      JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_industry_series_id CHECK (series_id > 0),
    CONSTRAINT ck_industry_series_extra CHECK (jsonb_typeof(extra_json) = 'object')
) TABLESPACE pg_default;

INSERT INTO govern.industry_series_registry (
    series_id, series_code, industry_code, name_zh,
    country_code, metric_type, unit, extra_json
)
VALUES
    (1, 'US_PCB_PPI',           'pcb',           '美国裸PCB制造业PPI', 'US', 'price_index', 'index', '{"fred_series_id":"PCU3344123344120"}'::jsonb),
    (2, 'US_SEMICONDUCTOR_PPI', 'semiconductor', '美国半导体制造业PPI', 'US', 'price_index', 'index', '{"fred_series_id":"PCU334413334413"}'::jsonb)
ON CONFLICT (series_id) DO UPDATE SET
    series_code = EXCLUDED.series_code,
    industry_code = EXCLUDED.industry_code,
    name_zh = EXCLUDED.name_zh,
    country_code = EXCLUDED.country_code,
    metric_type = EXCLUDED.metric_type,
    unit = EXCLUDED.unit,
    enabled = TRUE,
    extra_json = EXCLUDED.extra_json;

CREATE TABLE IF NOT EXISTS ods.industry_indicator_observation (
    series_id        SMALLINT NOT NULL REFERENCES govern.industry_series_registry(series_id),
    observation_date DATE NOT NULL,
    source           SMALLINT NOT NULL REFERENCES govern.data_source_registry(source_id),
    value            NUMERIC(30,10) NOT NULL,
    extra_json       JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uk_industry_indicator_observation PRIMARY KEY (series_id, observation_date, source),
    CONSTRAINT ck_industry_indicator_extra CHECK (jsonb_typeof(extra_json) = 'object')
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_industry_indicator_date
    ON ods.industry_indicator_observation (observation_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.industry_indicator_observation', 'observation_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS govern.commodity_spot_registry (
    spot_id          SMALLINT PRIMARY KEY,
    spot_code        VARCHAR(48) NOT NULL UNIQUE,
    commodity_code   VARCHAR(16) NOT NULL,
    name_zh          VARCHAR(96) NOT NULL,
    market_code      VARCHAR(16) NOT NULL,
    currency         CHAR(3) NOT NULL,
    unit             VARCHAR(32) NOT NULL,
    enabled          BOOLEAN NOT NULL DEFAULT TRUE,
    extra_json       JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_commodity_spot_id CHECK (spot_id > 0),
    CONSTRAINT ck_commodity_spot_extra CHECK (jsonb_typeof(extra_json) = 'object')
) TABLESPACE pg_default;

INSERT INTO govern.commodity_spot_registry (
    spot_id, spot_code, commodity_code, name_zh,
    market_code, currency, unit, extra_json
)
VALUES
    (1, 'CN_REBAR_99QH',   'RB', '螺纹钢现货',       '99QH', 'CNY', 'cny_per_tonne',    '{"akshare_symbol":"螺纹钢"}'::jsonb),
    (2, 'CN_SGE_GOLD_AM',  'AU', '上海金基准价早盘', 'SGE',  'CNY', 'cny_per_gram',     '{"source_field":"早盘价"}'::jsonb),
    (3, 'CN_SGE_GOLD_PM',  'AU', '上海金基准价晚盘', 'SGE',  'CNY', 'cny_per_gram',     '{"source_field":"晚盘价"}'::jsonb),
    (4, 'CN_SGE_SILVER_AM','AG', '上海银基准价早盘', 'SGE',  'CNY', 'cny_per_kilogram', '{"source_field":"早盘价"}'::jsonb),
    (5, 'CN_SGE_SILVER_PM','AG', '上海银基准价晚盘', 'SGE',  'CNY', 'cny_per_kilogram', '{"source_field":"晚盘价"}'::jsonb)
ON CONFLICT (spot_id) DO UPDATE SET
    spot_code = EXCLUDED.spot_code,
    commodity_code = EXCLUDED.commodity_code,
    name_zh = EXCLUDED.name_zh,
    market_code = EXCLUDED.market_code,
    currency = EXCLUDED.currency,
    unit = EXCLUDED.unit,
    enabled = TRUE,
    extra_json = EXCLUDED.extra_json;

CREATE TABLE IF NOT EXISTS ods.commodity_spot_daily (
    spot_id     SMALLINT NOT NULL REFERENCES govern.commodity_spot_registry(spot_id),
    quote_date  DATE NOT NULL,
    source      SMALLINT NOT NULL REFERENCES govern.data_source_registry(source_id),
    price       NUMERIC(30,10) NOT NULL,
    extra_json  JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uk_commodity_spot_daily PRIMARY KEY (spot_id, quote_date, source),
    CONSTRAINT ck_commodity_spot_extra CHECK (jsonb_typeof(extra_json) = 'object')
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_commodity_spot_date
    ON ods.commodity_spot_daily (quote_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.commodity_spot_daily', 'quote_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS ods.bars_futures_zh_daily_nf (
    security_id BIGINT NOT NULL REFERENCES ods.security_registry(id),
    trade_date DATE NOT NULL,
    open DECIMAL(20,4) NOT NULL,
    high DECIMAL(20,4) NOT NULL,
    low DECIMAL(20,4) NOT NULL,
    close DECIMAL(20,4) NOT NULL,
    volume BIGINT,
    amount BIGINT,
    preclose DECIMAL(20,4),
    pct_chg DECIMAL(10,4),
    CONSTRAINT uk_bars_futures_zh_daily_nf PRIMARY KEY (security_id, trade_date)
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_bars_futures_zh_daily_nf_date
    ON ods.bars_futures_zh_daily_nf (trade_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.bars_futures_zh_daily_nf', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

COMMENT ON TABLE govern.industry_series_registry IS 'Minimal industry indicator identities for Opportunity Discovery.';
COMMENT ON TABLE ods.industry_indicator_observation IS 'Raw industry indicator values by date and source.';
COMMENT ON TABLE govern.commodity_spot_registry IS 'Commodity spot series identities; separate from futures contracts.';
COMMENT ON TABLE ods.commodity_spot_daily IS 'Raw commodity spot prices by quote date and source.';
COMMENT ON TABLE ods.bars_futures_zh_daily_nf IS 'Unadjusted daily bars for mainland China futures contracts.';
