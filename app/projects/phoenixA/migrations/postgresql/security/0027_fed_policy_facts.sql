-- Official target bounds share the existing immutable economic-release journal.
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM govern.data_source_registry WHERE
   (source_id=22 AND source_code<>'federalreserve') OR (source_code='federalreserve' AND source_id<>22))
 THEN RAISE EXCEPTION 'Federal Reserve source identity conflicts with registry'; END IF;
END $$;
INSERT INTO govern.data_source_registry(source_id,source_code,display_name,enabled)
VALUES(22,'federalreserve','Federal Reserve official policy statements',true)
ON CONFLICT(source_id) DO NOTHING;

ALTER TABLE ods.macro_risk_release DROP CONSTRAINT macro_risk_release_metric_unit_check;
ALTER TABLE ods.macro_risk_release ADD CONSTRAINT macro_risk_release_metric_unit_check CHECK(
 (metric IN('CPI_HEADLINE_MOM_SA','CPI_CORE_MOM_SA','CPI_HEADLINE_YOY_NSA','CPI_CORE_YOY_NSA','UNEMPLOYMENT_RATE_SA',
            'FED_POLICY_TARGET_LOWER','FED_POLICY_TARGET_UPPER') AND unit='percent') OR
 (metric='NFP_PAYROLL_CHANGE_SA' AND unit='thousand_persons'));
ALTER TABLE ods.macro_risk_release ADD CONSTRAINT macro_risk_release_policy_shape_check CHECK(
 metric NOT IN('FED_POLICY_TARGET_LOWER','FED_POLICY_TARGET_UPPER') OR
 (source=22 AND reference_period IS NULL AND consensus IS NULL AND actual IS NOT NULL
  AND source_actual_updated_at IS NOT NULL AND source_actual_updated_at=scheduled_at AND first_seen_at>=scheduled_at));

ALTER TABLE dwd.us_risk_event_notice DROP CONSTRAINT us_risk_event_notice_kind_check;
ALTER TABLE dwd.us_risk_event_notice DROP CONSTRAINT us_risk_event_notice_asset_check;
ALTER TABLE dwd.us_risk_event_notice DROP CONSTRAINT us_risk_event_notice_shape_check;
ALTER TABLE dwd.us_risk_event_notice ADD CONSTRAINT us_risk_event_notice_kind_check CHECK(kind IN(
 'INTRADAY','CPI_PREPARE','CPI_RELEASE','CPI_UPDATE','MACRO_CHANGE','ECON_PREPARE','ECON_RELEASE','ECON_UPDATE','POLICY_RELEASE','POLICY_UPDATE'));
ALTER TABLE dwd.us_risk_event_notice ADD CONSTRAINT us_risk_event_notice_asset_check CHECK(asset IN(
 'SPX','NDX','CPI','JOBS','US2Y','US10Y','US30Y','BRENT','DXY','FOMC'));
ALTER TABLE dwd.us_risk_event_notice ADD CONSTRAINT us_risk_event_notice_shape_check CHECK(
 (kind='INTRADAY' AND asset IN('SPX','NDX') AND input_observation_id IS NOT NULL AND release_observation_id IS NULL AND source_at IS NOT NULL AND scheduled_at IS NULL AND level>0) OR
 (kind='MACRO_CHANGE' AND asset IN('US2Y','US10Y','US30Y','BRENT','DXY') AND metric=asset AND input_observation_id IS NOT NULL AND release_observation_id IS NULL AND scheduled_at IS NULL AND level>0) OR
 (kind IN('CPI_PREPARE','CPI_RELEASE','CPI_UPDATE') AND asset='CPI' AND input_observation_id IS NULL AND release_observation_id IS NOT NULL AND scheduled_at IS NOT NULL AND level=0) OR
 (kind IN('ECON_PREPARE','ECON_RELEASE','ECON_UPDATE') AND asset='JOBS' AND input_observation_id IS NULL AND release_observation_id IS NOT NULL AND scheduled_at IS NOT NULL AND level=0) OR
 (kind IN('POLICY_RELEASE','POLICY_UPDATE') AND asset='FOMC' AND metric='FED_POLICY_TARGET_RANGE' AND input_observation_id IS NULL AND release_observation_id IS NOT NULL AND scheduled_at IS NOT NULL AND source_at IS NOT NULL AND level=0));
