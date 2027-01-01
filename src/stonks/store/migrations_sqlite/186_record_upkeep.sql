-- two-way: new tables, the old version ignores them.
-- What keeps a sealed and a public record honest over time
-- (docs/requirements/lead.md, Gap 1).
--
-- record_restores             each restore of a backup, per declared record:
--                             when it ran and the last session the restored
--                             record holds. The sessions the restore lost
--                             can only be sealed again as entries marked
--                             rebuilt, with the date (REQ-LEAD-SEAL-6).
-- broker_flow_answers         a deposit or withdrawal on the broker's
--                             statement that the owner said is not this
--                             portfolio's money (REQ-LEAD-SEAL-7).
-- record_publication_updates  each time a public record was written again
--                             after a month end (REQ-LEAD-PUB-7), with the
--                             hash of the files.

CREATE TABLE IF NOT EXISTS record_restores (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id    TEXT NOT NULL REFERENCES records(id),
    backup_id    TEXT NOT NULL,
    last_session TEXT,                          -- NULL: no session was sealed yet
    restored_at  TEXT NOT NULL                  -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_record_restores ON record_restores (record_id, id);

CREATE TABLE IF NOT EXISTS broker_flow_answers (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    flow_key     TEXT NOT NULL,                 -- the day and the amount on the statement
    actor        TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    created_at   TEXT NOT NULL,
    UNIQUE (portfolio_id, flow_key)
);

CREATE TABLE IF NOT EXISTS record_publication_updates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id  TEXT NOT NULL REFERENCES records(id),
    files_hash TEXT NOT NULL,
    files_json TEXT NOT NULL,                   -- {name: sha256}
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_record_publication_updates
    ON record_publication_updates (record_id, id);

CREATE TRIGGER IF NOT EXISTS record_restores_no_update
BEFORE UPDATE ON record_restores
BEGIN
    SELECT RAISE(ABORT, 'record_restores is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_restores_no_delete
BEFORE DELETE ON record_restores
BEGIN
    SELECT RAISE(ABORT, 'record_restores is append-only');
END;

CREATE TRIGGER IF NOT EXISTS broker_flow_answers_no_update
BEFORE UPDATE ON broker_flow_answers
BEGIN
    SELECT RAISE(ABORT, 'broker_flow_answers is append-only');
END;

CREATE TRIGGER IF NOT EXISTS broker_flow_answers_no_delete
BEFORE DELETE ON broker_flow_answers
BEGIN
    SELECT RAISE(ABORT, 'broker_flow_answers is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publication_updates_no_update
BEFORE UPDATE ON record_publication_updates
BEGIN
    SELECT RAISE(ABORT, 'record_publication_updates is append-only');
END;

CREATE TRIGGER IF NOT EXISTS record_publication_updates_no_delete
BEFORE DELETE ON record_publication_updates
BEGIN
    SELECT RAISE(ABORT, 'record_publication_updates is append-only');
END;
