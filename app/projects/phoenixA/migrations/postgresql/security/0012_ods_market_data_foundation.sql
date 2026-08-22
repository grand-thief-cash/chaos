-- ODS market-data foundation.
--
-- This file contains final CREATE definitions only. Corrections to tables
-- owned by 0001 are folded into 0001 instead of patched here.

CREATE TABLE IF NOT EXISTS ods.margin_summary_daily (
    trade_date               DATE NOT NULL PRIMARY KEY,
    financing_balance        NUMERIC(30,4),
    financing_buy            NUMERIC(30,4),
    financing_repay          NUMERIC(30,4),
    securities_balance       NUMERIC(30,4),
    securities_sell_volume   NUMERIC(30,4),
    margin_total_balance      NUMERIC(30,4)
) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.margin_summary_daily', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);
COMMENT ON TABLE ods.margin_summary_daily IS
    'AmazingData 沪深融资融券市场汇总，按交易日一行；不是单一证券事实。';

-- symbol is a capital-flow channel code, not a security identifier.
CREATE TABLE IF NOT EXISTS ods.hsgt_daily (
    symbol                    VARCHAR(16) NOT NULL,
    trade_date                DATE NOT NULL,
    net_buy                   NUMERIC(30,4),
    buy_amount                NUMERIC(30,4),
    sell_amount               NUMERIC(30,4),
    cumulative_net_buy        NUMERIC(30,4),
    capital_inflow            NUMERIC(30,4),
    quota_balance             NUMERIC(30,4),
    holding_market_value      NUMERIC(30,4),
    leading_stock_name        VARCHAR(64),
    leading_stock_symbol      VARCHAR(32),
    leading_stock_pct_chg     NUMERIC(20,6),
    benchmark_value           NUMERIC(20,6),
    benchmark_pct_chg         NUMERIC(20,6),
    CONSTRAINT uk_hsgt_daily PRIMARY KEY (symbol, trade_date)
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_hsgt_daily_date
    ON ods.hsgt_daily (trade_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.hsgt_daily', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);
COMMENT ON TABLE ods.hsgt_daily IS
    '沪深港通通道级日频资金流。symbol 表示北向/南向/通道，不是证券代码。';

-- symbol is a QVIX series code (50ETF/300INDEX...), not a security identity.
CREATE TABLE IF NOT EXISTS ods.option_qvix_daily (
    symbol       VARCHAR(16) NOT NULL,
    trade_date   DATE NOT NULL,
    open         NUMERIC(20,6) NOT NULL,
    high         NUMERIC(20,6) NOT NULL,
    low          NUMERIC(20,6) NOT NULL,
    close        NUMERIC(20,6) NOT NULL,
    CONSTRAINT uk_option_qvix_daily PRIMARY KEY (symbol, trade_date)
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_option_qvix_daily_date
    ON ods.option_qvix_daily (trade_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.option_qvix_daily', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);
COMMENT ON TABLE ods.option_qvix_daily IS
    'AKShare QVIX 指标序列；symbol 是指标序列代码，不是证券主数据。';

CREATE TABLE IF NOT EXISTS ods.option_daily_stats (
    exchange                       VARCHAR(8) NOT NULL,
    underlying_security_id         BIGINT NOT NULL REFERENCES ods.security_registry(id),
    trade_date                     DATE NOT NULL,
    underlying_name                VARCHAR(64) NOT NULL DEFAULT '',
    contract_count                 BIGINT,
    turnover                       BIGINT,
    volume                         BIGINT,
    call_volume                    BIGINT,
    put_volume                     BIGINT,
    put_call_volume_ratio          NUMERIC(20,6),
    open_interest                  BIGINT,
    call_open_interest             BIGINT,
    put_open_interest              BIGINT,
    put_call_open_interest_ratio   NUMERIC(20,6),
    CONSTRAINT uk_option_daily_stats
        PRIMARY KEY (exchange, underlying_security_id, trade_date)
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_option_daily_stats_date
    ON ods.option_daily_stats (trade_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.option_daily_stats', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);
COMMENT ON TABLE ods.option_daily_stats IS
    '上交所、深交所股票期权每日统计；标的统一引用 security_registry。';

CREATE TABLE IF NOT EXISTS govern.macro_series_registry (
    series_id        SMALLINT PRIMARY KEY,
    series_code      VARCHAR(32) NOT NULL UNIQUE,
    name_zh          VARCHAR(64) NOT NULL,
    category         VARCHAR(32) NOT NULL,
    country_code     CHAR(2) NOT NULL,
    tenor_months     SMALLINT,
    unit             VARCHAR(32) NOT NULL,
    source_field     VARCHAR(64) NOT NULL,
    enabled          BOOLEAN NOT NULL DEFAULT TRUE,
    extra_json       JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_macro_series_id CHECK (series_id > 0),
    CONSTRAINT ck_macro_series_extra
        CHECK (jsonb_typeof(extra_json) = 'object')
) TABLESPACE pg_default;

INSERT INTO govern.macro_series_registry (
    series_id,
    series_code,
    name_zh,
    category,
    country_code,
    tenor_months,
    unit,
    source_field
)
VALUES
    (1,  'CN_GOVT_2Y',     '中国国债收益率2年',      'bond_yield',   'CN', 24,   'percent',          '中国国债收益率2年'),
    (2,  'CN_GOVT_5Y',     '中国国债收益率5年',      'bond_yield',   'CN', 60,   'percent',          '中国国债收益率5年'),
    (3,  'CN_GOVT_10Y',    '中国国债收益率10年',     'bond_yield',   'CN', 120,  'percent',          '中国国债收益率10年'),
    (4,  'CN_GOVT_30Y',    '中国国债收益率30年',     'bond_yield',   'CN', 360,  'percent',          '中国国债收益率30年'),
    (5,  'CN_GOVT_10Y_2Y', '中国国债收益率10年-2年', 'yield_spread', 'CN', NULL, 'percentage_point', '中国国债收益率10年-2年'),
    (6,  'CN_GDP_YOY',     '中国GDP年增率',           'gdp_yoy',      'CN', NULL, 'percent',          '中国GDP年增率'),
    (7,  'US_GOVT_2Y',     '美国国债收益率2年',       'bond_yield',   'US', 24,   'percent',          '美国国债收益率2年'),
    (8,  'US_GOVT_5Y',     '美国国债收益率5年',       'bond_yield',   'US', 60,   'percent',          '美国国债收益率5年'),
    (9,  'US_GOVT_10Y',    '美国国债收益率10年',      'bond_yield',   'US', 120,  'percent',          '美国国债收益率10年'),
    (10, 'US_GOVT_30Y',    '美国国债收益率30年',      'bond_yield',   'US', 360,  'percent',          '美国国债收益率30年'),
    (11, 'US_GOVT_10Y_2Y', '美国国债收益率10年-2年',  'yield_spread', 'US', NULL, 'percentage_point', '美国国债收益率10年-2年'),
    (12, 'US_GDP_YOY',     '美国GDP年增率',            'gdp_yoy',      'US', NULL, 'percent',          '美国GDP年增率')
ON CONFLICT (series_id) DO UPDATE SET
    series_code = EXCLUDED.series_code,
    name_zh = EXCLUDED.name_zh,
    category = EXCLUDED.category,
    country_code = EXCLUDED.country_code,
    tenor_months = EXCLUDED.tenor_months,
    unit = EXCLUDED.unit,
    source_field = EXCLUDED.source_field,
    enabled = TRUE;

CREATE TABLE IF NOT EXISTS ods.macro_indicator_daily (
    series_id        SMALLINT NOT NULL
                     REFERENCES govern.macro_series_registry(series_id),
    observation_date DATE NOT NULL,
    source           SMALLINT NOT NULL
                     REFERENCES govern.data_source_registry(source_id),
    value             NUMERIC(30,10) NOT NULL,
    extra_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uk_macro_indicator_daily
        PRIMARY KEY (series_id, observation_date, source),
    CONSTRAINT ck_macro_indicator_extra
        CHECK (jsonb_typeof(extra_json) = 'object')
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_macro_indicator_date
    ON ods.macro_indicator_daily (observation_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.macro_indicator_daily', 'observation_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS ods.security_valuation_daily (
    security_id       BIGINT NOT NULL REFERENCES ods.security_registry(id),
    trade_date        DATE NOT NULL,
    source            SMALLINT NOT NULL
                      REFERENCES govern.data_source_registry(source_id),
    close             NUMERIC(30,10),
    pct_change        NUMERIC(30,10),
    market_cap        NUMERIC(30,4),
    float_market_cap  NUMERIC(30,4),
    total_shares      NUMERIC(30,4),
    float_shares      NUMERIC(30,4),
    pe_ttm            NUMERIC(30,10),
    pe_static         NUMERIC(30,10),
    pb                NUMERIC(30,10),
    peg               NUMERIC(30,10),
    pcf               NUMERIC(30,10),
    ps                NUMERIC(30,10),
    extra_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uk_security_valuation_daily
        PRIMARY KEY (security_id, trade_date, source),
    CONSTRAINT ck_security_valuation_extra
        CHECK (jsonb_typeof(extra_json) = 'object')
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_security_valuation_date
    ON ods.security_valuation_daily (trade_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.security_valuation_daily', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS ods.earnings_consensus_snapshot (
    security_id        BIGINT NOT NULL REFERENCES ods.security_registry(id),
    as_of_date         DATE NOT NULL,
    fiscal_year        SMALLINT NOT NULL,
    source             SMALLINT NOT NULL
                       REFERENCES govern.data_source_registry(source_id),
    eps_mean           NUMERIC(30,10),
    eps_low            NUMERIC(30,10),
    eps_high           NUMERIC(30,10),
    eps_q25            NUMERIC(30,10),
    eps_median         NUMERIC(30,10),
    eps_q75            NUMERIC(30,10),
    institution_count  INTEGER,
    industry_mean      NUMERIC(30,10),
    bvps_mean          NUMERIC(30,10),
    roe_mean           NUMERIC(30,10),
    cfps_mean          NUMERIC(30,10),
    net_profit_mean    NUMERIC(30,4),
    revenue_mean       NUMERIC(30,4),
    report_count       INTEGER,
    rating_counts_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    latest_report_date DATE,
    extra_json         JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uk_earnings_consensus_snapshot
        PRIMARY KEY (security_id, as_of_date, fiscal_year, source),
    CONSTRAINT ck_earnings_consensus_rating_counts
        CHECK (jsonb_typeof(rating_counts_json) = 'object'),
    CONSTRAINT ck_earnings_consensus_extra
        CHECK (jsonb_typeof(extra_json) = 'object'),
    CONSTRAINT ck_earnings_consensus_year
        CHECK (fiscal_year BETWEEN 1900 AND 2200)
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_earnings_consensus_date
    ON ods.earnings_consensus_snapshot (as_of_date DESC) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.earnings_consensus_snapshot', 'as_of_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

COMMENT ON TABLE govern.macro_series_registry IS
    'Governed macro series identities and provider field mapping.';
COMMENT ON TABLE ods.macro_indicator_daily IS
    'One macro-series value per observation date and source.';
COMMENT ON TABLE ods.security_valuation_daily IS
    'Security-level daily valuation snapshot; one wide row per security/date/source.';
COMMENT ON TABLE ods.earnings_consensus_snapshot IS
    'Point-in-time security earnings consensus by fiscal year and source.';

CREATE TABLE IF NOT EXISTS ods.security_event (
    id          BIGSERIAL PRIMARY KEY,
    security_id BIGINT NOT NULL REFERENCES ods.security_registry(id),
    source      SMALLINT NOT NULL REFERENCES govern.data_source_registry(source_id),
    event_type  VARCHAR(32) NOT NULL,
    event_date  DATE NOT NULL,
    title       VARCHAR(512) NOT NULL,
    url         TEXT,
    data_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uk_security_event
        UNIQUE (security_id, source, event_type, event_date, title),
    CONSTRAINT ck_security_event_data
        CHECK (jsonb_typeof(data_json) = 'object')
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_se_security_date
    ON ods.security_event (security_id, event_date DESC) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_se_type_date
    ON ods.security_event (event_type, event_date DESC) TABLESPACE warm_storage;
COMMENT ON TABLE ods.security_event IS
    'Point-in-time security announcements and disclosure schedules.';

CREATE TABLE IF NOT EXISTS ods.bars_index_global_daily_nf (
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
    CONSTRAINT uk_bars_index_global_daily_nf
        PRIMARY KEY (security_id, trade_date)
) TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_bigdnf_trade_date
    ON ods.bars_index_global_daily_nf (trade_date) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.bars_index_global_daily_nf', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS ods.bars_fx_global_daily_nf (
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
    CONSTRAINT uk_bars_fx_global_daily_nf
        PRIMARY KEY (security_id, trade_date)
) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.bars_fx_global_daily_nf', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS ods.bars_futures_global_daily_nf (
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
    CONSTRAINT uk_bars_futures_global_daily_nf
        PRIMARY KEY (security_id, trade_date)
) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.bars_futures_global_daily_nf', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS ods.bars_stock_us_daily_nf (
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
    CONSTRAINT uk_bars_stock_us_daily_nf
        PRIMARY KEY (security_id, trade_date)
) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.bars_stock_us_daily_nf', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

CREATE TABLE IF NOT EXISTS ods.bars_stock_hk_daily_nf (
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
    CONSTRAINT uk_bars_stock_hk_daily_nf
        PRIMARY KEY (security_id, trade_date)
) TABLESPACE warm_storage;
SELECT create_hypertable(
    'ods.bars_stock_hk_daily_nf', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);
