-- A newer version of a strategy (REQ-LEAD-LIB-7). Additive and two-way: the
-- old version ignores the table.
--
-- A registered strategy never changes (REQ-STRAT-REG-11), so a changed one is
-- a strategy of its own. Its author links it to the one it was made from, and
-- the followers of the older one see what changed. A link moves nobody. One
-- strategy has at most one older version. Making and undoing a link is in
-- audit_log.
CREATE TABLE IF NOT EXISTS strategy_newer_versions (
    newer_id   TEXT PRIMARY KEY REFERENCES strategies(id) ON DELETE CASCADE,
    older_id   TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    linked_at  TEXT NOT NULL,
    CHECK (newer_id <> older_id)
);

CREATE INDEX IF NOT EXISTS idx_strategy_newer_versions_older
    ON strategy_newer_versions(older_id);
