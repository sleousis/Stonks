-- Execution quality: note history, arrival quotes and the cost gap alert.
--
-- 1. journal_note_versions (REQ-BOOKS-TCA-12): one row per save of an order
--    note, the first text included. journal_notes stays the current text.
--    Triggers write the rows, so no writer can forget one. A version is
--    never changed. Rows go only with their note, when the person who wrote
--    it deletes the account. A note edited before this migration starts
--    with the text it has now: its earlier text was not kept.
-- 2. orders.arrival_bid, arrival_ask, arrival_quote_at (REQ-EXEC-TCA-3): the
--    live quote Stonks held when it sent the order, in the instrument's major
--    unit like the fills. NULL without a live quote with both sides.
-- 3. tca_gap_alerts (REQ-EXEC-TCA-5, REQ-BOOKS-TCA-10): what the cost gap
--    alert already said about a portfolio, one of its strategies or one
--    order type, so nobody hears it again before as many new fills.

CREATE TABLE IF NOT EXISTS journal_note_versions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id      INTEGER NOT NULL REFERENCES journal_notes(id) ON DELETE CASCADE,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    version      INTEGER NOT NULL CHECK (version >= 1),
    note         TEXT NOT NULL,
    saved_by     TEXT NOT NULL,      -- "user:<id>" | "service:<name>"
    saved_at     TEXT NOT NULL,
    UNIQUE (note_id, version)
);

CREATE INDEX IF NOT EXISTS idx_journal_note_versions_portfolio
    ON journal_note_versions(portfolio_id);

CREATE TRIGGER IF NOT EXISTS journal_note_versions_no_update
BEFORE UPDATE ON journal_note_versions
BEGIN
    SELECT RAISE(ABORT, 'journal_note_versions is append-only');
END;

INSERT INTO journal_note_versions (note_id, portfolio_id, version, note, saved_by, saved_at)
SELECT n.id, n.portfolio_id, 1, n.note, n.author, n.updated_at
  FROM journal_notes n
 WHERE NOT EXISTS (SELECT 1 FROM journal_note_versions v WHERE v.note_id = n.id);

CREATE TRIGGER IF NOT EXISTS journal_notes_first_version
AFTER INSERT ON journal_notes
BEGIN
    INSERT INTO journal_note_versions (note_id, portfolio_id, version, note, saved_by, saved_at)
    VALUES (NEW.id, NEW.portfolio_id, 1, NEW.note, NEW.author, NEW.updated_at);
END;

-- Only the author edits a note, so the author saved every version.
CREATE TRIGGER IF NOT EXISTS journal_notes_next_version
AFTER UPDATE OF note ON journal_notes
WHEN NEW.note IS NOT OLD.note
BEGIN
    INSERT INTO journal_note_versions (note_id, portfolio_id, version, note, saved_by, saved_at)
    SELECT NEW.id, NEW.portfolio_id, COALESCE(MAX(version), 0) + 1, NEW.note, NEW.author,
           NEW.updated_at
      FROM journal_note_versions WHERE note_id = NEW.id;
END;

ALTER TABLE orders ADD COLUMN arrival_bid REAL CHECK (arrival_bid IS NULL OR arrival_bid > 0);
ALTER TABLE orders ADD COLUMN arrival_ask REAL CHECK (arrival_ask IS NULL OR arrival_ask > 0);
ALTER TABLE orders ADD COLUMN arrival_quote_at TEXT;   -- ISO-8601 UTC, the quote's own time

CREATE TABLE IF NOT EXISTS tca_gap_alerts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    live_since   TEXT NOT NULL,      -- the day the portfolio last moved to real money
    scope        TEXT NOT NULL CHECK (scope IN ('portfolio', 'strategy', 'order_type')),
    scope_key    TEXT NOT NULL DEFAULT '',  -- the strategy id or order type
    measured     INTEGER NOT NULL,   -- measured orders of the scope since live_since
    mean_bps     REAL NOT NULL,
    low_bps      REAL NOT NULL,
    high_bps     REAL NOT NULL,
    alerted_at   TEXT NOT NULL       -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_tca_gap_alerts_scope
    ON tca_gap_alerts(portfolio_id, live_since, scope, scope_key, id);
