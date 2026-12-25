-- Time off and the rehearsals before real money.
--
-- downtime_holds (REQ-EXEC-DOWN-6): when Stonks was off for at least one
-- full trading session, a real-money portfolio sends closes but holds new
-- entries until its owner confirms. One row per portfolio and time off.
-- changes_json lists what changed meanwhile (fills booked, stops that
-- ended). A row is written once and updated once, by the confirmation.
--
-- live_rehearsals (REQ-EXEC-STAGE-7, REQ-EXEC-DOWN-8): the rehearsals the
-- gate to live_small asks for. Each row is one rehearsal a person ran and
-- the checks Stonks made afterwards (the gateway answers, the reconcile
-- finds no drift, and for the time-off drill the stops stayed at the
-- broker). Append only.

CREATE TABLE IF NOT EXISTS downtime_holds (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id  TEXT NOT NULL,
    off_from      TEXT NOT NULL,             -- last sign of life before (UTC)
    off_until     TEXT NOT NULL,             -- when Stonks started again (UTC)
    sessions      INTEGER NOT NULL CHECK (sessions >= 1),  -- full sessions missed
    changes_json  TEXT NOT NULL DEFAULT '[]',
    opened_at     TEXT NOT NULL,
    confirmed_at  TEXT,
    confirmed_by  TEXT,
    UNIQUE (portfolio_id, off_until)
);

CREATE INDEX IF NOT EXISTS downtime_holds_open ON downtime_holds (portfolio_id, confirmed_at);

CREATE TRIGGER IF NOT EXISTS downtime_holds_never_deleted
BEFORE DELETE ON downtime_holds
BEGIN
    SELECT RAISE(ABORT, 'downtime holds are execution history and are never deleted');
END;

CREATE TRIGGER IF NOT EXISTS downtime_holds_confirmed_once
BEFORE UPDATE ON downtime_holds
WHEN OLD.confirmed_at IS NOT NULL
  OR NEW.portfolio_id IS NOT OLD.portfolio_id
  OR NEW.off_from IS NOT OLD.off_from
  OR NEW.off_until IS NOT OLD.off_until
  OR NEW.sessions IS NOT OLD.sessions
  OR NEW.changes_json IS NOT OLD.changes_json
  OR NEW.opened_at IS NOT OLD.opened_at
BEGIN
    SELECT RAISE(ABORT, 'a downtime hold is only ever confirmed, once');
END;

CREATE TABLE IF NOT EXISTS live_rehearsals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id  TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('reauth', 'gateway_restart',
                      'forced_disconnect', 'broker_outage', 'downtime')),
    ran_at        TEXT NOT NULL,             -- when the checks ran (UTC)
    ran_by        TEXT NOT NULL,
    stage         TEXT,                      -- the portfolio's stage then
    passed        INTEGER NOT NULL CHECK (passed IN (0, 1)),
    checks_json   TEXT NOT NULL,             -- [{name, ok, detail}]
    note          TEXT
);

CREATE INDEX IF NOT EXISTS live_rehearsals_latest ON live_rehearsals (portfolio_id, kind, ran_at);

CREATE TRIGGER IF NOT EXISTS live_rehearsals_never_updated
BEFORE UPDATE ON live_rehearsals
BEGIN
    SELECT RAISE(ABORT, 'rehearsals are execution history and are never changed');
END;

CREATE TRIGGER IF NOT EXISTS live_rehearsals_never_deleted
BEFORE DELETE ON live_rehearsals
BEGIN
    SELECT RAISE(ABORT, 'rehearsals are execution history and are never deleted');
END;
