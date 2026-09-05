-- Isolate contradictory provider OHLC from canonical market-data tables while
-- retaining an auditable copy, then make the invariant impossible to violate.

CREATE TABLE IF NOT EXISTS govern.market_data_quality_issue (
    dataset       VARCHAR(96) NOT NULL,
    security_id   BIGINT NOT NULL,
    trade_date    DATE NOT NULL,
    issue_code    VARCHAR(64) NOT NULL,
    row_data      JSONB NOT NULL,
    detected_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uk_market_data_quality_issue
        PRIMARY KEY (dataset, security_id, trade_date, issue_code),
    CONSTRAINT ck_market_data_quality_issue_payload
        CHECK (jsonb_typeof(row_data) = 'object')
) TABLESPACE warm_storage;

COMMENT ON TABLE govern.market_data_quality_issue IS
    'Provider market rows excluded from canonical ODS because a declared data-quality invariant failed; row_data preserves the rejected source-shaped observation for audit and later repair.';

INSERT INTO govern.market_data_quality_issue (
    dataset, security_id, trade_date, issue_code, row_data
)
SELECT
    'ods.bars_fx_global_daily_nf', security_id, trade_date,
    'OHLC_BOUNDS_INVALID', to_jsonb(b)
FROM ods.bars_fx_global_daily_nf AS b
WHERE high < GREATEST(open, close, low)
   OR low > LEAST(open, close, high)
ON CONFLICT DO NOTHING;

DELETE FROM ods.bars_fx_global_daily_nf
WHERE high < GREATEST(open, close, low)
   OR low > LEAST(open, close, high);

INSERT INTO govern.market_data_quality_issue (
    dataset, security_id, trade_date, issue_code, row_data
)
SELECT
    'ods.bars_futures_global_daily_nf', security_id, trade_date,
    'OHLC_BOUNDS_INVALID', to_jsonb(b)
FROM ods.bars_futures_global_daily_nf AS b
WHERE high < GREATEST(open, close, low)
   OR low > LEAST(open, close, high)
ON CONFLICT DO NOTHING;

DELETE FROM ods.bars_futures_global_daily_nf
WHERE high < GREATEST(open, close, low)
   OR low > LEAST(open, close, high);

ALTER TABLE ods.bars_fx_global_daily_nf
    DROP CONSTRAINT IF EXISTS ck_bars_fx_global_daily_nf_ohlc,
    ADD CONSTRAINT ck_bars_fx_global_daily_nf_ohlc CHECK (
        high >= GREATEST(open, close, low)
        AND low <= LEAST(open, close, high)
    );

ALTER TABLE ods.bars_futures_global_daily_nf
    DROP CONSTRAINT IF EXISTS ck_bars_futures_global_daily_nf_ohlc,
    ADD CONSTRAINT ck_bars_futures_global_daily_nf_ohlc CHECK (
        high >= GREATEST(open, close, low)
        AND low <= LEAST(open, close, high)
    );

-- Provider rows with a trustworthy close but contradictory intraday extrema
-- remain available as close-only observations. This matches the already
-- supported close-only semantics of deterministic CFFEX QVIX calculations.
UPDATE ods.option_qvix_daily
SET open = NULL,
    high = NULL,
    low = NULL,
    methodology = 'PROVIDER_CLOSE_ONLY_INVALID_OHLC'
WHERE source = 'OPTBBS'
  AND close IS NOT NULL
  AND (
      (open IS NULL OR high IS NULL OR low IS NULL)
      OR high < GREATEST(open, close, low)
      OR low > LEAST(open, close, high)
  )
  AND NOT (open IS NULL AND high IS NULL AND low IS NULL);

ALTER TABLE ods.option_qvix_daily
    DROP CONSTRAINT IF EXISTS ck_option_qvix_daily_ohlc,
    ADD CONSTRAINT ck_option_qvix_daily_ohlc CHECK (
        close IS NOT NULL
        AND (
            (open IS NULL AND high IS NULL AND low IS NULL)
            OR (
                open IS NOT NULL AND high IS NOT NULL AND low IS NOT NULL
                AND high >= GREATEST(open, close, low)
                AND low <= LEAST(open, close, high)
            )
        )
    );
