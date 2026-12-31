-- The strategy library (REQ-LEAD-LIB-2, REQ-LEAD-LIB-6). Additive and
-- two-way: the old version ignores the table and the columns.
--
-- lab_lockbox_answers  what the kept back months said about one set of
--                      rules, for a lab run an admin let into the lockbox:
--                      worse than the practice months, about the same, or
--                      too little to tell. rules_key is a hash of what the
--                      strategy trades, never its rules. Append-only.
-- flow_lineages        copied_looks and copied_tries are the results and
--                      settings already seen on the strategy this one was
--                      copied from, as they were when it was copied.
CREATE TABLE IF NOT EXISTS lab_lockbox_answers (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    rules_key      TEXT NOT NULL,
    run_id         TEXT NOT NULL,
    lockbox_start  TEXT NOT NULL,
    window_end     TEXT NOT NULL,
    answer         TEXT NOT NULL CHECK (answer IN ('worse', 'same', 'too_little')),
    sessions       INTEGER NOT NULL,
    reason         TEXT NOT NULL,
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lab_lockbox_answers_rules ON lab_lockbox_answers(rules_key, id);

CREATE TRIGGER IF NOT EXISTS lab_lockbox_answers_no_update
BEFORE UPDATE ON lab_lockbox_answers
BEGIN
    SELECT RAISE(ABORT, 'lab_lockbox_answers is append-only');
END;

CREATE TRIGGER IF NOT EXISTS lab_lockbox_answers_no_delete
BEFORE DELETE ON lab_lockbox_answers
BEGIN
    SELECT RAISE(ABORT, 'lab_lockbox_answers is append-only');
END;

ALTER TABLE flow_lineages ADD COLUMN copied_looks INTEGER NOT NULL DEFAULT 0;
ALTER TABLE flow_lineages ADD COLUMN copied_tries INTEGER NOT NULL DEFAULT 0;
