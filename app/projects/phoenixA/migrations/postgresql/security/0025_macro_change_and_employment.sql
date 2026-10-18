-- Extend the existing facts/notice journal; existing identities remain intact.
ALTER TABLE ods.macro_risk_release DROP CONSTRAINT macro_risk_release_metric_check;
ALTER TABLE ods.macro_risk_release DROP CONSTRAINT macro_risk_release_unit_check;
ALTER TABLE ods.macro_risk_release ADD CONSTRAINT macro_risk_release_metric_unit_check CHECK(
 (metric IN('CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA','CPI_HEADLINE_YOY_NSA','CPI_CORE_YOY_NSA','UNEMPLOYMENT_RATE_SA') AND unit='percent') OR
 (metric='NFP_PAYROLL_CHANGE_SA' AND unit='thousand_persons'));

ALTER TABLE dwd.us_risk_event_notice DROP CONSTRAINT us_risk_event_notice_kind_check;
ALTER TABLE dwd.us_risk_event_notice DROP CONSTRAINT us_risk_event_notice_asset_check;
ALTER TABLE dwd.us_risk_event_notice DROP CONSTRAINT us_risk_event_notice_check;
ALTER TABLE dwd.us_risk_event_notice DROP CONSTRAINT us_risk_event_notice_check1;
ALTER TABLE dwd.us_risk_event_notice ADD CONSTRAINT us_risk_event_notice_receipt_check CHECK(received_at>=evaluated_at);
ALTER TABLE dwd.us_risk_event_notice ADD CONSTRAINT us_risk_event_notice_kind_check CHECK(kind IN(
 'INTRADAY','CPI_PREPARE','CPI_RELEASE','CPI_UPDATE','MACRO_CHANGE','ECON_PREPARE','ECON_RELEASE','ECON_UPDATE'));
ALTER TABLE dwd.us_risk_event_notice ADD CONSTRAINT us_risk_event_notice_asset_check CHECK(asset IN('SPX','NDX','CPI','JOBS','US2Y','US10Y','US30Y','BRENT','DXY'));
ALTER TABLE dwd.us_risk_event_notice ADD CONSTRAINT us_risk_event_notice_shape_check CHECK(
 (kind='INTRADAY' AND asset IN('SPX','NDX') AND input_observation_id IS NOT NULL AND release_observation_id IS NULL AND source_at IS NOT NULL AND scheduled_at IS NULL AND level>0) OR
 (kind='MACRO_CHANGE' AND asset IN('US2Y','US10Y','US30Y','BRENT','DXY') AND metric=asset AND input_observation_id IS NOT NULL AND release_observation_id IS NULL AND scheduled_at IS NULL AND level>0) OR
 (kind IN('CPI_PREPARE','CPI_RELEASE','CPI_UPDATE') AND asset='CPI' AND input_observation_id IS NULL AND release_observation_id IS NOT NULL AND scheduled_at IS NOT NULL AND level=0) OR
 (kind IN('ECON_PREPARE','ECON_RELEASE','ECON_UPDATE') AND asset='JOBS' AND input_observation_id IS NULL AND release_observation_id IS NOT NULL AND scheduled_at IS NOT NULL AND level=0));

-- One mutable consumer cursor per source stream. Notice facts remain immutable.
-- Seed the initial source state without broadcasting historical imports.
CREATE TABLE dwd.macro_change_cursor(
 cursor_key varchar(64) PRIMARY KEY,
 ruleset_version varchar(32) NOT NULL,
 last_observation_id varchar(64) NOT NULL REFERENCES ods.us_risk_observation(observation_id),
 source_session varchar(10) NOT NULL,
 max_up_level smallint NOT NULL CHECK(max_up_level BETWEEN 0 AND 2),
 max_down_level smallint NOT NULL CHECK(max_down_level BETWEEN 0 AND 2),
 updated_at timestamptz NOT NULL DEFAULT now()
);
