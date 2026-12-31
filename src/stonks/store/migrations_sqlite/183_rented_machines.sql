-- A machine rented for one lab run (REQ-LEAD-RENT-1 to -3). The row is
-- written before the machine is asked for, with every hour it may live, so
-- the money is held while it runs. An ended rental keeps what it cost.
-- run_id is the lab job. Who said yes is in the audit log.
CREATE TABLE IF NOT EXISTS rented_machines (
    id             TEXT PRIMARY KEY,
    run_id         TEXT NOT NULL,
    provider       TEXT NOT NULL,
    offer          TEXT NOT NULL,
    hour_eur       REAL NOT NULL CHECK (hour_eur >= 0),
    tax_rate       REAL NOT NULL CHECK (tax_rate >= 0),
    reserved_hours INTEGER NOT NULL CHECK (reserved_hours > 0),
    reserved_eur   REAL NOT NULL CHECK (reserved_eur >= 0),
    started_at     TEXT NOT NULL,
    delete_at      TEXT NOT NULL,
    machine_id     TEXT,
    token_id       TEXT,
    ended_at       TEXT,
    cost_eur       REAL,
    end_reason     TEXT
);
-- One open machine per run, whatever is pressed twice.
CREATE UNIQUE INDEX IF NOT EXISTS idx_rented_machines_open_run
    ON rented_machines(run_id) WHERE ended_at IS NULL;
