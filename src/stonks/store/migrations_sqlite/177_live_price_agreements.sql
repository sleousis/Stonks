-- What the data vendor answered, in writing, about who may see its live
-- prices (REQ-LEAD-LIVE-9, owner decision LEAD7).
--
-- One row each time an admin records an answer. The latest row of a source
-- holds: only `agreed` lets people other than the holder of the data key see
-- that source's live prices. No row, or `refused`, changes nothing.
--   source       the vendor whose key the install streams with (eodhd).
--   answered_on  the date on the vendor's answer.
--   note         where the answer is kept, in the admin's words.
-- Rows are never changed or deleted.

CREATE TABLE IF NOT EXISTS live_price_agreements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    answer      TEXT NOT NULL CHECK (answer IN ('agreed', 'refused')),
    answered_on TEXT NOT NULL,                        -- ISO date
    note        TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL                         -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_live_price_agreements
    ON live_price_agreements(source, id);

CREATE TRIGGER IF NOT EXISTS live_price_agreements_no_update
BEFORE UPDATE ON live_price_agreements
BEGIN
    SELECT RAISE(ABORT, 'live_price_agreements is append-only');
END;

CREATE TRIGGER IF NOT EXISTS live_price_agreements_no_delete
BEFORE DELETE ON live_price_agreements
BEGIN
    SELECT RAISE(ABORT, 'live_price_agreements is append-only');
END;
