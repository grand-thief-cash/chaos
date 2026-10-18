CREATE TABLE dwd.us_risk_event_notice(
 notice_id varchar(64) PRIMARY KEY,
 event_key varchar(64) UNIQUE NOT NULL,
 scope_key varchar(200) NOT NULL,
 ruleset_version varchar(32) NOT NULL,
 kind varchar(16) NOT NULL CHECK(kind IN('INTRADAY','CPI_PREPARE','CPI_RELEASE','CPI_UPDATE')),
 asset varchar(8) NOT NULL CHECK(asset IN('SPX','NDX','CPI')),
 metric varchar(32) NOT NULL,
 level smallint NOT NULL CHECK(level BETWEEN 0 AND 2),
 transition varchar(16) NOT NULL CHECK(transition IN('OPEN','UPGRADE','PREPARE','RELEASE','UPDATE')),
 source_session varchar(10) NOT NULL CHECK(source_session=to_char(source_session::date,'YYYY-MM-DD')),
 source_at timestamptz,
 scheduled_at timestamptz,
 input_observation_id varchar(64) REFERENCES ods.us_risk_observation(observation_id),
 release_observation_id varchar(64) REFERENCES ods.macro_risk_release(observation_id),
 consensus_observation_id varchar(64) REFERENCES ods.macro_risk_release(observation_id),
 reference_state_id varchar(64) REFERENCES dwd.us_risk_daily_state(state_id),
 evaluated_at timestamptz NOT NULL,
 received_at timestamptz NOT NULL CHECK(received_at>=evaluated_at),
 evidence jsonb NOT NULL CHECK(jsonb_typeof(evidence)='object'),
 CHECK((kind='INTRADAY' AND asset IN('SPX','NDX') AND input_observation_id IS NOT NULL AND release_observation_id IS NULL AND source_at IS NOT NULL AND scheduled_at IS NULL AND level>0) OR
       (kind<>'INTRADAY' AND asset='CPI' AND input_observation_id IS NULL AND release_observation_id IS NOT NULL AND scheduled_at IS NOT NULL AND level=0))
);
CREATE INDEX us_risk_event_scope ON dwd.us_risk_event_notice(scope_key,level DESC,received_at DESC);
CREATE INDEX us_risk_event_received ON dwd.us_risk_event_notice(received_at DESC,notice_id);
