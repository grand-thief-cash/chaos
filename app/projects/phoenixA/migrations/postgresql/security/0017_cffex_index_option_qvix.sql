-- Official CFFEX index-option contract days and traceable calculated QVIX.

ALTER TABLE ods.option_qvix_daily
    ALTER COLUMN open DROP NOT NULL,
    ALTER COLUMN high DROP NOT NULL,
    ALTER COLUMN low DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS source VARCHAR(16) NOT NULL DEFAULT 'OPTBBS',
    ADD COLUMN IF NOT EXISTS methodology VARCHAR(64) NOT NULL DEFAULT 'PROVIDER_OHLC';

COMMENT ON TABLE ods.option_qvix_daily IS
    'Daily QVIX observations. Provider series may carry OHLC; calculations from official daily settlement archives intentionally carry close only.';
COMMENT ON COLUMN ods.option_qvix_daily.source IS
    'Observation lineage, for example OPTBBS or CFFEX.';
COMMENT ON COLUMN ods.option_qvix_daily.methodology IS
    'Provider or deterministic calculation methodology/version.';

CREATE TABLE IF NOT EXISTS ods.cffex_index_option_daily (
    contract_code               VARCHAR(32) NOT NULL,
    trade_date                  DATE NOT NULL,
    product_code                VARCHAR(4) NOT NULL,
    contract_month              CHAR(6) NOT NULL,
    option_type                 CHAR(1) NOT NULL,
    strike_price                NUMERIC(20,6) NOT NULL,
    open                        NUMERIC(20,6),
    high                        NUMERIC(20,6),
    low                         NUMERIC(20,6),
    volume                      BIGINT NOT NULL DEFAULT 0,
    turnover                    NUMERIC(30,6),
    open_interest               BIGINT NOT NULL DEFAULT 0,
    open_interest_change        BIGINT,
    close                       NUMERIC(20,6),
    settlement_price            NUMERIC(20,6),
    previous_settlement_price   NUMERIC(20,6),
    change1                     NUMERIC(20,6),
    change2                     NUMERIC(20,6),
    delta                       NUMERIC(20,8),
    source_file                 VARCHAR(64) NOT NULL,
    ingested_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uk_cffex_index_option_daily
        PRIMARY KEY (contract_code, trade_date),
    CONSTRAINT ck_cffex_index_option_product
        CHECK (product_code IN ('IO', 'MO', 'HO')),
    CONSTRAINT ck_cffex_index_option_type
        CHECK (option_type IN ('C', 'P')),
    CONSTRAINT ck_cffex_index_option_strike
        CHECK (strike_price > 0),
    CONSTRAINT ck_cffex_index_option_volume
        CHECK (volume >= 0),
    CONSTRAINT ck_cffex_index_option_open_interest
        CHECK (open_interest >= 0)
) TABLESPACE warm_storage;

CREATE INDEX IF NOT EXISTS idx_cffex_index_option_product_date
    ON ods.cffex_index_option_daily (product_code, trade_date DESC)
    TABLESPACE warm_storage;
CREATE INDEX IF NOT EXISTS idx_cffex_index_option_contract_month
    ON ods.cffex_index_option_daily (product_code, contract_month, trade_date DESC)
    TABLESPACE warm_storage;

SELECT create_hypertable(
    'ods.cffex_index_option_daily', 'trade_date',
    if_not_exists => TRUE, chunk_time_interval => INTERVAL '1 year'
);

COMMENT ON TABLE ods.cffex_index_option_daily IS
    'Official CFFEX daily IO/MO/HO option-contract observations retained verbatim enough to reproduce end-of-day QVIX calculations.';
COMMENT ON COLUMN ods.cffex_index_option_daily.source_file IS
    'CFFEX archive member filename used for audit and replay.';
