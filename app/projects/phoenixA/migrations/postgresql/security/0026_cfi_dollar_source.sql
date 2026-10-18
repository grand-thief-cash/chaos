-- Register the independent public CFI quote without changing old identities.
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM govern.data_source_registry WHERE
  (source_id=21 AND source_code<>'cfi') OR (source_code='cfi' AND source_id<>21))
 THEN RAISE EXCEPTION 'CFI source identity conflicts with existing registry'; END IF;
END $$;
INSERT INTO govern.data_source_registry(source_id,source_code,display_name,enabled)
VALUES(21,'cfi','CFI public dollar-index quote',true) ON CONFLICT(source_id) DO NOTHING;
