-- Extend the immutable observation journal, retaining all prior metric and unit rules.
-- The original inline CASE check references two columns. Its generated name can vary.
DO $$
DECLARE units_name text;
BEGIN
 IF EXISTS (SELECT 1 FROM govern.data_source_registry WHERE
   (source_id=23 AND source_code<>'tiingo') OR (source_code='tiingo' AND source_id<>23))
 THEN RAISE EXCEPTION 'Tiingo source identity conflicts with registry'; END IF;
 INSERT INTO govern.data_source_registry(source_id,source_code,display_name,enabled)
 VALUES (23,'tiingo','Tiingo daily market close',true) ON CONFLICT(source_id) DO NOTHING;

 SELECT conname INTO STRICT units_name FROM pg_constraint
 WHERE conrelid = 'ods.us_risk_observation'::regclass AND contype = 'c'
   AND pg_get_constraintdef(oid) LIKE '%unit%CASE%usd_per_barrel%usd_per_share%index_points%';
 EXECUTE format('ALTER TABLE ods.us_risk_observation DROP CONSTRAINT %I', units_name);
 ALTER TABLE ods.us_risk_observation
   DROP CONSTRAINT us_risk_observation_metric_check,
   ADD CONSTRAINT us_risk_observation_metric_check CHECK (
     metric IN ('US2Y','US10Y','US30Y','BRENT','DXY','SPX','NDX','SOX','VIX','SPY','QQQ','SOXX','HY_OAS','ETF_CLOSE')),
   ADD CONSTRAINT us_risk_observation_metric_unit_check CHECK (
     unit = CASE WHEN metric IN ('US2Y','US10Y','US30Y','HY_OAS') THEN 'percent'
                 WHEN metric='BRENT' THEN 'usd_per_barrel'
                 WHEN metric IN ('SPY','QQQ','SOXX','ETF_CLOSE') THEN 'usd_per_share' ELSE 'index_points' END);
END $$;
