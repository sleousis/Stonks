-- two-way: new tables, the old version ignores them.
-- What stands beside a real-money record, and how a sealed one becomes
-- public (docs/requirements/lead.md, Gap 1).
--
-- live_gap_days          the gap between a real result and its replayed
--                        test, split by cause, one row per session, in the
--                        portfolio's currency (REQ-LEAD-GAP-10). Written
--                        again on each run: a rerun reads revised data.
-- trial_reruns           the newest weekly rerun of the exact version on
--                        trial over its days on trial (REQ-LEAD-GAP-9). A
--                        rerun is not a test: it counts no look.
-- trial_rerun_moves      each past value a rerun gave differently, for the
--                        same version and code: revised data moved it.
-- record_reports         the reports of a record after the sessions fixed
--                        when it was declared (REQ-LEAD-PROOF-2).
-- record_publish_checks  the install owner's record of the legal check and
--                        of the data vendor's written agreement, with the
--                        date and outcome (REQ-LEAD-PUB-10).
-- record_publish_switches  the install's publish switch, one row per
--                        change. No row: off.
-- record_publications    each time an owner published or withdrew a record
--                        (REQ-LEAD-PUB-1), with the hash of the exact files
--                        the owner saw. The newest row wins.

CREATE TABLE IF NOT EXISTS live_gap_days (
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    session_date TEXT NOT NULL,
    value        REAL NOT NULL,                 -- at the start of the session
    gap          REAL NOT NULL,                 -- real minus replay
    parts_json   TEXT NOT NULL,                 -- {part: money}
    computed_at  TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, session_date)
);

CREATE TABLE IF NOT EXISTS trial_reruns (
    strategy_id    TEXT NOT NULL REFERENCES strategies(id),
    version        TEXT NOT NULL,               -- hash of the code, settings and fitted model
    on_trial_since TEXT NOT NULL,
    through        TEXT,                        -- last session, NULL when it did not run
    missing        TEXT,                        -- why it did not run
    points_json    TEXT NOT NULL,               -- [[day, growth of 1], ...]
    ran_at         TEXT NOT NULL,
    PRIMARY KEY (strategy_id, version, on_trial_since)
);

CREATE TABLE IF NOT EXISTS trial_rerun_moves (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id    TEXT NOT NULL REFERENCES strategies(id),
    version        TEXT NOT NULL,
    on_trial_since TEXT NOT NULL,
    day            TEXT NOT NULL,
    old_growth     REAL NOT NULL,
    new_growth     REAL NOT NULL,
    found_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trial_rerun_moves
    ON trial_rerun_moves (strategy_id, version, on_trial_since, id);

CREATE TABLE IF NOT EXISTS record_reports (
    record_id      TEXT NOT NULL REFERENCES records(id),
    after_sessions INTEGER NOT NULL CHECK (after_sessions > 0),
    session        TEXT NOT NULL,               -- the last session it covers
    decision       TEXT NOT NULL CHECK (decision IN ('keep', 'watch', 'stop')),
    report_json    TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    PRIMARY KEY (record_id, after_sessions)
);

CREATE TABLE IF NOT EXISTS record_publish_checks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL CHECK (kind IN ('legal_check', 'data_agreement')),
    done_on    TEXT NOT NULL,                   -- the day it was done, ISO date
    passed     INTEGER NOT NULL CHECK (passed IN (0, 1)),
    note       TEXT NOT NULL CHECK (length(trim(note)) > 0),
    actor      TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS record_publish_switches (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    enabled    INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    actor      TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS record_publications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id  TEXT NOT NULL REFERENCES records(id),
    action     TEXT NOT NULL CHECK (action IN ('publish', 'withdraw')),
    label      TEXT NOT NULL CHECK (length(trim(label)) > 0),
    files_hash TEXT NOT NULL,                   -- over the name and SHA-256 of each file
    files_json TEXT NOT NULL,                   -- {name: sha256}
    address    TEXT NOT NULL,                   -- the public address of the page
    host       TEXT NOT NULL,
    actor      TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_record_publications ON record_publications (record_id, id);

CREATE TRIGGER IF NOT EXISTS trial_rerun_moves_no_update
BEFORE UPDATE ON trial_rerun_moves
BEGIN
    SELECT RAISE(ABORT, 'trial_rerun_moves is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trial_rerun_moves_no_delete
BEFORE DELETE ON trial_rerun_moves
BEGIN
    SELECT RAISE(ABORT, 'trial_rerun_moves is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_reports_no_update
BEFORE UPDATE ON record_reports
BEGIN
    SELECT RAISE(ABORT, 'record_reports is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_reports_no_delete
BEFORE DELETE ON record_reports
BEGIN
    SELECT RAISE(ABORT, 'record_reports is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publish_checks_no_update
BEFORE UPDATE ON record_publish_checks
BEGIN
    SELECT RAISE(ABORT, 'record_publish_checks is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publish_checks_no_delete
BEFORE DELETE ON record_publish_checks
BEGIN
    SELECT RAISE(ABORT, 'record_publish_checks is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publish_switches_no_update
BEFORE UPDATE ON record_publish_switches
BEGIN
    SELECT RAISE(ABORT, 'record_publish_switches is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publish_switches_no_delete
BEFORE DELETE ON record_publish_switches
BEGIN
    SELECT RAISE(ABORT, 'record_publish_switches is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publications_no_update
BEFORE UPDATE ON record_publications
BEGIN
    SELECT RAISE(ABORT, 'record_publications is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publications_no_delete
BEFORE DELETE ON record_publications
BEGIN
    SELECT RAISE(ABORT, 'record_publications is append-only');
END;
