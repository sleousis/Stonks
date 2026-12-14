-- What a tick ran with, and when a past P&L day changed.
--
-- tick_runs.settings_hash is the SHA-256 of the effective settings the tick
-- used (the TOML base with the console overrides laid on top), and
-- settings_overrides_json the override values in force at that time
-- (REQ-ACCT-SET-7). Overrides never hold secrets.
--
-- portfolio_runs.construction_json is the book's constructor and every knob
-- value of that run, so the console can show what changed since the run
-- before (REQ-PORT-CON-16).
--
-- pnl_corrections records each change to a past day's snapshot value
-- (REQ-PORT-PNL-19): a snapshot written later for a day that already had
-- one with another value, or a snapshot updated in place. The P&L reads
-- the newest snapshot per day, so the affected days recompute on the next
-- read. A snapshot is a correction only when its day is before the day it
-- was written, so the same-day reruns and syncs of today are not.
-- Rows are never updated or deleted.

ALTER TABLE tick_runs ADD COLUMN settings_hash TEXT;
ALTER TABLE tick_runs ADD COLUMN settings_overrides_json TEXT;

ALTER TABLE portfolio_runs ADD COLUMN construction_json TEXT;

CREATE TABLE IF NOT EXISTS pnl_corrections (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id   TEXT NOT NULL,
    as_of          TEXT NOT NULL,                 -- the day that changed
    previous_value REAL NOT NULL,
    new_value      REAL NOT NULL,
    snapshot_id    INTEGER NOT NULL,              -- the snapshot that now counts
    source         TEXT NOT NULL,                 -- tick, sync or import
    tick_id        TEXT,
    recorded_at    TEXT NOT NULL                  -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_pnl_corrections_portfolio
    ON pnl_corrections (portfolio_id, as_of);

CREATE TRIGGER IF NOT EXISTS pnl_corrections_on_insert
AFTER INSERT ON portfolio_snapshots
WHEN NEW.as_of IS NOT NULL
 AND NEW.as_of < substr(NEW.taken_at, 1, 10)
 AND EXISTS (
     SELECT 1 FROM portfolio_snapshots p
      WHERE p.portfolio_id IS NEW.portfolio_id AND p.as_of = NEW.as_of AND p.id < NEW.id
 )
 AND (
     SELECT p.total_value FROM portfolio_snapshots p
      WHERE p.portfolio_id IS NEW.portfolio_id AND p.as_of = NEW.as_of AND p.id < NEW.id
      ORDER BY p.id DESC LIMIT 1
 ) <> NEW.total_value
BEGIN
    INSERT INTO pnl_corrections
        (portfolio_id, as_of, previous_value, new_value, snapshot_id, source, tick_id, recorded_at)
    VALUES (
        COALESCE(NEW.portfolio_id, (SELECT portfolio_id FROM portfolio_snapshots WHERE id = NEW.id)),
        NEW.as_of,
        (SELECT p.total_value FROM portfolio_snapshots p
          WHERE p.portfolio_id IS NEW.portfolio_id AND p.as_of = NEW.as_of AND p.id < NEW.id
          ORDER BY p.id DESC LIMIT 1),
        NEW.total_value,
        NEW.id,
        NEW.source,
        NEW.tick_id,
        strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    );
END;

CREATE TRIGGER IF NOT EXISTS pnl_corrections_on_update
AFTER UPDATE OF total_value ON portfolio_snapshots
WHEN NEW.as_of IS NOT NULL
 AND NEW.as_of < substr(NEW.taken_at, 1, 10)
 AND OLD.total_value <> NEW.total_value
BEGIN
    INSERT INTO pnl_corrections
        (portfolio_id, as_of, previous_value, new_value, snapshot_id, source, tick_id, recorded_at)
    VALUES (
        NEW.portfolio_id, NEW.as_of, OLD.total_value, NEW.total_value, NEW.id, NEW.source,
        NEW.tick_id, strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    );
END;

CREATE TRIGGER IF NOT EXISTS pnl_corrections_no_update
BEFORE UPDATE ON pnl_corrections
BEGIN
    SELECT RAISE(ABORT, 'pnl_corrections is append-only');
END;

CREATE TRIGGER IF NOT EXISTS pnl_corrections_no_delete
BEFORE DELETE ON pnl_corrections
BEGIN
    SELECT RAISE(ABORT, 'pnl_corrections is append-only');
END;
