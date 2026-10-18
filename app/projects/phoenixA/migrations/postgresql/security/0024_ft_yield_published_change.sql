DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM govern.data_source_registry WHERE
  (source_id=20 AND source_code<>'ft') OR (source_code='ft' AND source_id<>20))
 THEN RAISE EXCEPTION 'FT source identity conflicts with existing registry'; END IF;
END $$;
INSERT INTO govern.data_source_registry(source_id,source_code,display_name,enabled)
VALUES(20,'ft','FT Markets delayed benchmark yields',true) ON CONFLICT(source_id) DO NOTHING;
ALTER TABLE ods.us_risk_observation ADD COLUMN published_day_change_pp numeric
 CHECK(published_day_change_pp IS NULL OR
  (published_day_change_pp NOT IN('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)
   AND metric IN('US2Y','US10Y','US30Y') AND frequency='quote'));
