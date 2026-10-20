ALTER TYPE exec_type_enum ADD VALUE IF NOT EXISTS 'LONGRUN';
ALTER TABLE task_runs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ;
ALTER TABLE task_runs ADD COLUMN IF NOT EXISTS control_state VARCHAR(32) NOT NULL DEFAULT '';
ALTER TABLE task_runs ADD COLUMN IF NOT EXISTS stop_requested_at TIMESTAMPTZ;
ALTER TABLE task_runs ADD COLUMN IF NOT EXISTS longrun_snapshot JSONB NOT NULL DEFAULT '{}';
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_longrun_active ON task_runs(task_id) WHERE exec_type='LONGRUN' AND status IN ('SCHEDULED','RUNNING','CALLBACK_PENDING');
CREATE INDEX IF NOT EXISTS idx_longrun_heartbeat ON task_runs(heartbeat_at) WHERE exec_type='LONGRUN' AND end_time IS NULL;
