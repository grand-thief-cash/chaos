-- ============================================================
-- PhoenixA PostgreSQL Migration 0000: governed data sources
-- ============================================================
-- Data-source identity is defined before ODS/DWD/Govern facts so every
-- physical `source` column can store a compact SMALLINT foreign key.

CREATE SCHEMA IF NOT EXISTS govern;

CREATE TABLE IF NOT EXISTS govern.data_source_registry (
    source_id       SMALLINT PRIMARY KEY,
    source_code     VARCHAR(32) NOT NULL UNIQUE,
    display_name    VARCHAR(64) NOT NULL,
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_data_source_registry_id CHECK (source_id > 0),
    CONSTRAINT ck_data_source_registry_code
        CHECK (source_code = lower(btrim(source_code)) AND source_code <> '')
) TABLESPACE pg_default;

CREATE TABLE IF NOT EXISTS govern.data_source_alias (
    alias_code      VARCHAR(64) PRIMARY KEY,
    source_id       SMALLINT NOT NULL
                    REFERENCES govern.data_source_registry(source_id),
    CONSTRAINT ck_data_source_alias_code
        CHECK (
            alias_code = lower(btrim(alias_code))
            AND alias_code <> ''
        )
) TABLESPACE pg_default;

INSERT INTO govern.data_source_registry (
    source_id,
    source_code,
    display_name
)
VALUES
    (1,  'eastmoney',    '东方财富'),
    (2,  'ths',          '同花顺'),
    (3,  'akshare',      'AKShare'),
    (4,  'amazing_data', 'AmazingData'),
    (5,  'baostock',     'BaoStock'),
    (6,  'tushare',      'TuShare'),
    (7,  'jqdata',       '聚宽'),
    (8,  'mairui',       '麦蕊智数'),
    (9,  'csv_import',   'CSV Import'),
    (10, 'phoenixa',     'PhoenixA')
ON CONFLICT (source_id) DO UPDATE SET
    source_code = EXCLUDED.source_code,
    display_name = EXCLUDED.display_name,
    enabled = TRUE;

INSERT INTO govern.data_source_alias (alias_code, source_id)
VALUES
    ('eastmoney', 1),
    ('eastmoney_valuation', 1),
    ('eastmoney_consensus', 1),
    ('ths', 2),
    ('ths_consensus', 2),
    ('akshare', 3),
    ('amazing_data', 4),
    ('baostock', 5),
    ('tushare', 6),
    ('jqdata', 7),
    ('mairui', 8),
    ('csv_import', 9),
    ('phoenixa', 10)
ON CONFLICT (alias_code) DO UPDATE SET
    source_id = EXCLUDED.source_id;

CREATE OR REPLACE FUNCTION govern.resolve_data_source_id(p_source TEXT)
RETURNS SMALLINT
LANGUAGE sql
STABLE
AS $$
    SELECT a.source_id
    FROM govern.data_source_alias a
    WHERE a.alias_code = lower(btrim(coalesce(p_source, '')))
$$;

COMMENT ON TABLE govern.data_source_registry IS
    'Stable data-source identities. Fact tables store source_id in SMALLINT source columns.';
COMMENT ON TABLE govern.data_source_alias IS
    'Accepted legacy/input source codes normalized to a stable source identity.';
