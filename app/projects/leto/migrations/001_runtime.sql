CREATE TABLE IF NOT EXISTS schema_versions(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS runs(
 id uuid PRIMARY KEY, caller text NOT NULL, operation text NOT NULL, operation_version text NOT NULL,
 idempotency_hash text NOT NULL, request_hash text NOT NULL, input_hash text NOT NULL,
 prompt_hash text NOT NULL, schema_hash text, client_reference text NOT NULL DEFAULT '',
 status text NOT NULL CHECK(status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED','EXPIRED')),
 interactive boolean NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz,
 completed_at timestamptz, deadline_at timestamptz NOT NULL, payload_expires_at timestamptz NOT NULL,
 payload bytea, result bytea, result_meta jsonb, error_code text,
 fence bigint NOT NULL DEFAULT 0, heartbeat_at timestamptz, cancel_requested boolean NOT NULL DEFAULT false,
 UNIQUE(caller,idempotency_hash)
);
CREATE INDEX IF NOT EXISTS runs_queue ON runs(status,created_at);
CREATE TABLE IF NOT EXISTS attempts(
 id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE, caller text NOT NULL,
 stage text NOT NULL, selected_model text NOT NULL, actual_model text, provider text NOT NULL, key_id text NOT NULL,
 identity_source text, status text NOT NULL, error_code text,
 started_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz, lease_until timestamptz NOT NULL,
 reserved_tokens bigint NOT NULL, input_tokens bigint, output_tokens bigint,
 token_source text NOT NULL DEFAULT 'unknown', provider_ms bigint,
 estimated_cost numeric, usage_unknown boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS attempts_key ON attempts(key_id,started_at);
CREATE TABLE IF NOT EXISTS endpoint_health(
 endpoint text PRIMARY KEY, failures integer NOT NULL DEFAULT 0, cooldown_until timestamptz
);
CREATE TABLE IF NOT EXISTS run_events(
 id bigserial PRIMARY KEY, run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
 kind text NOT NULL, data jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS events_run ON run_events(run_id,id);
CREATE TABLE IF NOT EXISTS admin_audit(
 id bigserial PRIMARY KEY, actor text NOT NULL, action text NOT NULL, run_id uuid,
 created_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO schema_versions(version) VALUES(1) ON CONFLICT DO NOTHING;
