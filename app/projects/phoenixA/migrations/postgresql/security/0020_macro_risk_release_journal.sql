-- Immutable CPI facts; a collector receipt is not a publication or ingestion time.
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM govern.data_source_registry WHERE
   (source_id=16 AND source_code<>'baidu') OR (source_code='baidu' AND source_id<>16) OR
   (source_id=17 AND source_code<>'forexfactory') OR (source_code='forexfactory' AND source_id<>17))
 THEN RAISE EXCEPTION 'CPI source identity conflicts with existing registry'; END IF;
END $$;
INSERT INTO govern.data_source_registry(source_id,source_code,display_name,enabled)
VALUES (16,'baidu','百度财经',true),(17,'forexfactory','Forex Factory published calendar',true)
ON CONFLICT(source_id) DO NOTHING;

CREATE TABLE ods.macro_risk_release (
 observation_id varchar(64) PRIMARY KEY,
 event_key varchar(64) NOT NULL,
 metric varchar(40) NOT NULL CHECK(metric IN ('CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA','CPI_HEADLINE_YOY_NSA','CPI_CORE_YOY_NSA')),
 unit varchar(16) NOT NULL CHECK(unit='percent'),
 source smallint NOT NULL REFERENCES govern.data_source_registry(source_id),
 reference_period varchar(7) CHECK(reference_period IS NULL OR reference_period ~ '^\d{4}-(0[1-9]|1[0-2])$'),
 scheduled_at timestamptz NOT NULL,
 first_seen_at timestamptz NOT NULL,
 received_at timestamptz NOT NULL DEFAULT now(),
 source_actual_updated_at timestamptz,
 actual numeric CHECK(actual IS NULL OR actual NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)),
 consensus numeric CHECK(consensus IS NULL OR consensus NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)),
 previous numeric CHECK(previous IS NULL OR previous NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)),
 capture_phase varchar(16) NOT NULL CHECK(capture_phase IN ('PRE_RELEASE','POST_SCHEDULE')),
 source_title text NOT NULL DEFAULT '',
 content_hash varchar(64) NOT NULL,
 raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(raw_payload)='object')
);
-- Content hashes are deliberately not unique: a revised value can later revert.
CREATE INDEX macro_risk_release_stream ON ods.macro_risk_release(event_key,source,first_seen_at DESC);
CREATE INDEX macro_risk_release_calendar ON ods.macro_risk_release(metric,scheduled_at DESC);
