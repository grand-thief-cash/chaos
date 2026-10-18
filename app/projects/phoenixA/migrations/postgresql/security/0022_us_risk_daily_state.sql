-- Daily risk state and its in-product notices commit together.
CREATE SCHEMA IF NOT EXISTS dwd;
CREATE TABLE dwd.us_risk_daily_state(
 state_id varchar(64) PRIMARY KEY,
 parent_state_id varchar(64) REFERENCES dwd.us_risk_daily_state(state_id),
 asset varchar(8) NOT NULL CHECK(asset IN('SPX','NDX','SOX')),
 rule_version varchar(32) NOT NULL,
 source_session varchar(10) NOT NULL CHECK(source_session=to_char(source_session::date,'YYYY-MM-DD')),
 observation_id varchar(64) NOT NULL REFERENCES ods.us_risk_observation(observation_id),
 evaluated_at timestamptz NOT NULL,
 received_at timestamptz NOT NULL CHECK(received_at>=evaluated_at),
 bootstrap boolean NOT NULL,
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
 UNIQUE(asset,rule_version,source_session),
 CHECK((bootstrap AND parent_state_id IS NULL) OR (NOT bootstrap AND parent_state_id IS NOT NULL)),
 CHECK(payload->>'asset'=asset AND payload->>'session'=source_session AND payload->>'rule_version'=rule_version)
);
CREATE INDEX us_risk_daily_latest ON dwd.us_risk_daily_state(asset,rule_version,source_session DESC,received_at DESC);
CREATE TABLE dwd.us_risk_notice(
 notice_id varchar(64) PRIMARY KEY,
 event_key varchar(200) NOT NULL UNIQUE,
 state_id varchar(64) NOT NULL REFERENCES dwd.us_risk_daily_state(state_id),
 asset varchar(8) NOT NULL CHECK(asset IN('SPX','NDX','SOX')),
 rule_version varchar(32) NOT NULL,
 source_session varchar(10) NOT NULL,
 transition varchar(8) NOT NULL CHECK(transition IN('OPEN','UPGRADE','RESOLVE')),
 received_at timestamptz NOT NULL,
 evidence jsonb NOT NULL CHECK(jsonb_typeof(evidence)='object')
);
CREATE INDEX us_risk_notice_received ON dwd.us_risk_notice(received_at DESC,notice_id);
