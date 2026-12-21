-- two-way: new tables, the old version ignores them.
-- Declared and sealed records (REQ-LEAD-SEAL-1 to -5, -8) and their outside
-- timestamps (REQ-LEAD-SEAL-4).
--
-- records: what a trader declared before the first session of a portfolio's
-- record (strategy versions, rules, comparison index, start date). A record
-- is never edited or deleted.
--
-- record_private: one entry per sealed step, oldest first by seq. Seq 0 is
-- the declaration, then one entry per session and one per correction. The
-- payload holds the money figures (value, cash flows, fills, fees, stage,
-- versions). private_hash is SHA-256 over the secret random salt and the
-- payload, so the public layer can carry it without giving anything away.
--
-- record_public: the matching public entry (return in percent, date, stage,
-- counts, the private hash and the hash of the public entry before it). It
-- stays on this PC until its owner publishes it.
--
-- record_timestamp_switches: the owner's switch for outside timestamps of a
-- record (REQ-LEAD-SEAL-4), one row per change. The newest row wins.
--
-- record_timestamps: one row per try to get an outside timestamp for the
-- newest public entry. Only the public hash was sent. ok = 1 holds the
-- service's receipt, ok = 0 its error.
--
-- The triggers refuse any change or delete, and a session entry dated on or
-- before the declaration day. The owner of the file can drop a trigger, so
-- `stonks record verify` also works every entry out again from the ledger.

CREATE TABLE IF NOT EXISTS records (
    id            TEXT PRIMARY KEY,
    portfolio_id  TEXT NOT NULL,
    name          TEXT NOT NULL CHECK (length(trim(name)) > 0),
    benchmark     TEXT NOT NULL CHECK (length(trim(benchmark)) > 0),
    start_date    TEXT NOT NULL,                   -- ISO date of the first session
    versions_json TEXT NOT NULL,                   -- {strategy_id: version}
    rules_json    TEXT NOT NULL,                   -- the rules the trader declared
    declared_by   TEXT NOT NULL,
    declared_at   TEXT NOT NULL,                   -- ISO-8601 UTC
    CHECK (start_date > substr(declared_at, 1, 10))
);

CREATE INDEX IF NOT EXISTS idx_records_portfolio ON records (portfolio_id);

CREATE TABLE IF NOT EXISTS record_private (
    record_id    TEXT NOT NULL REFERENCES records(id),
    seq          INTEGER NOT NULL CHECK (seq >= 0),
    kind         TEXT NOT NULL CHECK (kind IN ('declare', 'session', 'correction')),
    session      TEXT NOT NULL,                    -- ISO date
    payload_json TEXT NOT NULL,
    salt         TEXT NOT NULL,                    -- secret, never leaves the PC
    private_hash TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (record_id, seq),
    CHECK ((kind = 'declare') = (seq = 0))
);

CREATE TABLE IF NOT EXISTS record_public (
    record_id    TEXT NOT NULL REFERENCES records(id),
    seq          INTEGER NOT NULL CHECK (seq >= 0),
    kind         TEXT NOT NULL CHECK (kind IN ('declare', 'session', 'correction')),
    session      TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash    TEXT NOT NULL,
    public_hash  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (record_id, seq)
);

CREATE TRIGGER IF NOT EXISTS record_private_after_declaration
BEFORE INSERT ON record_private
WHEN NEW.kind <> 'declare' AND (
    NEW.session <= (SELECT substr(declared_at, 1, 10) FROM records WHERE id = NEW.record_id)
    OR NEW.session < (SELECT start_date FROM records WHERE id = NEW.record_id)
)
BEGIN
    SELECT RAISE(ABORT, 'a record holds no session from before its declaration');
END;

CREATE TRIGGER IF NOT EXISTS records_no_update
BEFORE UPDATE ON records
BEGIN
    SELECT RAISE(ABORT, 'records are append-only');
END;

CREATE TRIGGER IF NOT EXISTS records_no_delete
BEFORE DELETE ON records
BEGIN
    SELECT RAISE(ABORT, 'records are append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_private_no_update
BEFORE UPDATE ON record_private
BEGIN
    SELECT RAISE(ABORT, 'record_private is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_private_no_delete
BEFORE DELETE ON record_private
BEGIN
    SELECT RAISE(ABORT, 'record_private is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_public_no_update
BEFORE UPDATE ON record_public
BEGIN
    SELECT RAISE(ABORT, 'record_public is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_public_no_delete
BEFORE DELETE ON record_public
BEGIN
    SELECT RAISE(ABORT, 'record_public is append-only');
END;

CREATE TABLE IF NOT EXISTS record_timestamp_switches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id   TEXT NOT NULL REFERENCES records(id),
    enabled     INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    actor       TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_record_timestamp_switches
    ON record_timestamp_switches (record_id, id);

CREATE TABLE IF NOT EXISTS record_timestamps (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id    TEXT NOT NULL REFERENCES records(id),
    seq          INTEGER NOT NULL,
    public_hash  TEXT NOT NULL,
    service      TEXT NOT NULL,
    ok           INTEGER NOT NULL CHECK (ok IN (0, 1)),
    receipt      TEXT,                             -- base64, when ok
    error        TEXT,                             -- a plain sentence, when not ok
    attempted_at TEXT NOT NULL,
    CHECK ((ok = 1) = (receipt IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_record_timestamps ON record_timestamps (record_id, seq, id);

CREATE TRIGGER IF NOT EXISTS record_timestamp_switches_no_update
BEFORE UPDATE ON record_timestamp_switches
BEGIN
    SELECT RAISE(ABORT, 'record_timestamp_switches is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_timestamp_switches_no_delete
BEFORE DELETE ON record_timestamp_switches
BEGIN
    SELECT RAISE(ABORT, 'record_timestamp_switches is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_timestamps_no_update
BEFORE UPDATE ON record_timestamps
BEGIN
    SELECT RAISE(ABORT, 'record_timestamps is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_timestamps_no_delete
BEFORE DELETE ON record_timestamps
BEGIN
    SELECT RAISE(ABORT, 'record_timestamps is append-only');
END;
