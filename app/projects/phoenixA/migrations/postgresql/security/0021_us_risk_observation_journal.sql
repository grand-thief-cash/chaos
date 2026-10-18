-- Independent US market facts; existing three-factor monitor is unchanged.
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM govern.data_source_registry WHERE
 (source_id=18 AND source_code<>'tencent') OR (source_code='tencent' AND source_id<>18) OR
 (source_id=19 AND source_code<>'cboe') OR (source_code='cboe' AND source_id<>19))
 THEN RAISE EXCEPTION 'US risk source identity conflicts with existing registry';END IF;
END $$;
INSERT INTO govern.data_source_registry(source_id,source_code,display_name,enabled)
VALUES(18,'tencent','腾讯财经',true),(19,'cboe','Cboe published daily history',true)
ON CONFLICT(source_id) DO NOTHING;
CREATE TABLE ods.us_risk_observation(
 observation_id varchar(64) PRIMARY KEY,
 stream_key varchar(64) NOT NULL,
 metric varchar(16) NOT NULL CHECK(metric IN('US2Y','US10Y','US30Y','BRENT','DXY','SPX','NDX','SOX','VIX','SPY','QQQ','SOXX')),
 source smallint NOT NULL REFERENCES govern.data_source_registry(source_id),
 provider_identity varchar(64) NOT NULL,
 frequency varchar(8) NOT NULL CHECK(frequency IN('daily','quote')),
 observation_date varchar(10) NOT NULL CHECK(observation_date=to_char(observation_date::date,'YYYY-MM-DD')),
 source_at timestamptz,
 first_seen_at timestamptz NOT NULL,
 received_at timestamptz NOT NULL,
 value numeric NOT NULL CHECK(value NOT IN('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)),
 unit varchar(20) NOT NULL CHECK(unit=CASE WHEN metric IN('US2Y','US10Y','US30Y') THEN 'percent' WHEN metric='BRENT' THEN 'usd_per_barrel' WHEN metric IN('SPY','QQQ','SOXX') THEN 'usd_per_share' ELSE 'index_points' END),
 baseline_value numeric CHECK(baseline_value IS NULL OR baseline_value NOT IN('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)),
 baseline_kind varchar(32) NOT NULL DEFAULT '' CHECK(baseline_kind IN('','previous_close','previous_settlement','previous_source_observation')),
 baseline_date varchar(10),
 source_title text NOT NULL DEFAULT '',
 content_hash varchar(64) NOT NULL,
 raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(raw_payload)='object'),
 CHECK((frequency='quote' AND source_at IS NOT NULL) OR (frequency='daily' AND source_at IS NULL)),
 CHECK((metric IN('US2Y','US10Y','US30Y')) OR (metric='VIX' AND value>=0) OR value>0),
 CHECK(baseline_date IS NULL OR (baseline_date=to_char(baseline_date::date,'YYYY-MM-DD') AND baseline_date<observation_date)),
 CHECK((baseline_value IS NULL AND baseline_kind='' AND baseline_date IS NULL) OR (baseline_value IS NOT NULL AND baseline_kind<>'')),
 CHECK(baseline_value IS NULL OR metric IN('US2Y','US10Y','US30Y') OR (metric='VIX' AND baseline_value>=0) OR baseline_value>0),
 CHECK(baseline_kind<>'previous_settlement' OR metric='BRENT'),
 CHECK(baseline_kind<>'previous_source_observation' OR baseline_date IS NOT NULL)
);
CREATE INDEX us_risk_stream_capture ON ods.us_risk_observation(stream_key,first_seen_at DESC);
CREATE INDEX us_risk_metric_date ON ods.us_risk_observation(metric,observation_date DESC,received_at DESC);
CREATE INDEX us_risk_latest ON ods.us_risk_observation(metric,source,provider_identity,frequency,observation_date DESC,source_at DESC,first_seen_at DESC);
