-- Small immutable observations; received_at preserves the first time we knew a vintage.
CREATE TABLE ods.macro_risk_observation (
 observation_id varchar(64) PRIMARY KEY,
 series_code varchar(40) NOT NULL,
 source smallint NOT NULL REFERENCES govern.data_source_registry(source_id),
 observed_at timestamptz NOT NULL,
 received_at timestamptz NOT NULL DEFAULT now(),
 value numeric(30,10) NOT NULL,
 unit varchar(20) NOT NULL,
 frequency varchar(12) NOT NULL CHECK (frequency IN ('quote','daily','monthly')),
 metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(metadata)='object')
);
CREATE INDEX macro_risk_observation_series_time ON ods.macro_risk_observation(series_code, observed_at DESC, received_at DESC);
CREATE TABLE dwd.macro_risk_snapshot (
 snapshot_id varchar(64) PRIMARY KEY,
 evaluated_at timestamptz NOT NULL,
 ruleset_version varchar(40) NOT NULL,
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object')
);
CREATE INDEX macro_risk_snapshot_time ON dwd.macro_risk_snapshot(evaluated_at DESC);
CREATE TABLE dwd.macro_risk_alert (
 alert_id varchar(64) PRIMARY KEY,
 snapshot_id varchar(64) NOT NULL REFERENCES dwd.macro_risk_snapshot(snapshot_id),
 created_at timestamptz NOT NULL,
 factor_code varchar(20) NOT NULL,
 event_type varchar(16) NOT NULL,
 severity varchar(12) NOT NULL,
 evidence jsonb NOT NULL
);
CREATE INDEX macro_risk_alert_time ON dwd.macro_risk_alert(created_at DESC);
