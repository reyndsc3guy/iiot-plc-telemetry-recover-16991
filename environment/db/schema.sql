-- Postgres 16 schema for the PLC telemetry recovery pipeline.
-- The unique key on (plc_id, seq_no) is the database-level idempotency
-- guard: replaying a checkpoint window upserts instead of duplicating.
-- The (plc_id, ts) index keeps alarm history range queries off the
-- full-table scan path that used to lock the history table.

CREATE TABLE IF NOT EXISTS telemetry_frames (
    plc_id   TEXT             NOT NULL,
    seq_no   BIGINT           NOT NULL,
    ts       DOUBLE PRECISION NOT NULL,
    register INTEGER          NOT NULL,
    value    DOUBLE PRECISION NOT NULL,
    crc      INTEGER          NOT NULL,
    PRIMARY KEY (plc_id, seq_no)
);

CREATE TABLE IF NOT EXISTS dead_letter_frames (
    id         BIGSERIAL PRIMARY KEY,
    plc_id     TEXT,
    seq_no     BIGINT,
    code       TEXT NOT NULL,
    detail     TEXT NOT NULL,
    raw        JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS checkpoints (
    name       TEXT PRIMARY KEY,
    frame_count BIGINT NOT NULL,
    committed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS alarm_history (
    plc_id   TEXT             NOT NULL,
    ts       DOUBLE PRECISION NOT NULL,
    code     TEXT             NOT NULL,
    severity TEXT             NOT NULL DEFAULT 'high',
    PRIMARY KEY (plc_id, ts, code)
);

CREATE INDEX IF NOT EXISTS idx_alarm_history_plc_ts
    ON alarm_history (plc_id, ts);

CREATE INDEX IF NOT EXISTS idx_telemetry_frames_plc_ts
    ON telemetry_frames (plc_id, ts);
