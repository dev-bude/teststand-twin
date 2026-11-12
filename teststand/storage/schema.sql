-- teststand results database (SQLite). Times are ISO 8601 local wall time; sim_t is simulation
-- time in seconds.

CREATE TABLE IF NOT EXISTS batches(
    id          INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    seed        INTEGER,
    units       INTEGER,
    sequence    TEXT,
    params_json TEXT
);

CREATE TABLE IF NOT EXISTS units(
    id            INTEGER PRIMARY KEY,
    batch_id      INTEGER REFERENCES batches(id),
    serial        TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    verdict       TEXT,                 -- PASS | FAIL | ERROR | ABORTED
    fail_reason   TEXT,
    params_json   TEXT,                 -- part parameters drawn for this unit (batch)
    sequence      TEXT,
    sequence_hash TEXT,                 -- sha256 prefix of the sequence file
    sim_version   TEXT,
    config_hash   TEXT,
    seed          INTEGER,
    notes_json    TEXT                  -- instrument IDs and other step notes
);

CREATE TABLE IF NOT EXISTS step_results(
    id          INTEGER PRIMARY KEY,
    unit_id     INTEGER NOT NULL REFERENCES units(id),
    step_id     TEXT NOT NULL,
    name        TEXT,                   -- measurement name; NULL for a step without readings
    value       REAL,
    unit        TEXT,
    lo          REAL,
    hi          REAL,
    verdict     TEXT NOT NULL,
    duration_ms INTEGER,
    error       TEXT
);

CREATE TABLE IF NOT EXISTS protocol_log(
    id         INTEGER PRIMARY KEY,
    unit_id    INTEGER REFERENCES units(id),
    ts         TEXT NOT NULL,
    sim_t      REAL,
    dir        TEXT NOT NULL,           -- tx | rx | evt
    device     TEXT,
    text       TEXT,
    latency_ms REAL,
    level      TEXT,
    step_id    TEXT,
    channel    TEXT
);

CREATE TABLE IF NOT EXISTS telemetry(
    id         INTEGER PRIMARY KEY,
    unit_id    INTEGER NOT NULL REFERENCES units(id),
    sim_t      REAL NOT NULL,
    frame_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_units_batch ON units(batch_id);
CREATE INDEX IF NOT EXISTS ix_steps_unit ON step_results(unit_id);
CREATE INDEX IF NOT EXISTS ix_steps_name ON step_results(step_id, name);
CREATE INDEX IF NOT EXISTS ix_log_unit ON protocol_log(unit_id);
CREATE INDEX IF NOT EXISTS ix_tele_unit ON telemetry(unit_id, sim_t);
