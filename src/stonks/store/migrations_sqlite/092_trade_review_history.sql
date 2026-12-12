-- A trade's review keeps its history (REQ-BOOKS-JRN-22).
--
-- trade_review_versions gets one row per save of a trade's review: the
-- playbook, the plan flag, the review text, tags and mistakes (JSON lists)
-- as saved, with who saved it and when. trade_annotations stays the
-- current review. A version is never changed: a trigger refuses an
-- update. Rows go only with their portfolio or when the person who wrote
-- them deletes their account (free text, accounts/erasure.py).
--
-- Reviews saved before this migration become version 1.

CREATE TABLE IF NOT EXISTS trade_review_versions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id  TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    trade_id      INTEGER NOT NULL,
    version       INTEGER NOT NULL CHECK (version >= 1),
    playbook_id   TEXT,
    followed_plan INTEGER CHECK (followed_plan IS NULL OR followed_plan IN (0, 1)),
    review        TEXT,
    tags_json     TEXT NOT NULL DEFAULT '[]',
    mistakes_json TEXT NOT NULL DEFAULT '[]',
    saved_by      TEXT NOT NULL,      -- "user:<id>" | "service:<name>"
    saved_at      TEXT NOT NULL,
    UNIQUE (portfolio_id, trade_id, version)
);

CREATE TRIGGER IF NOT EXISTS trade_review_versions_no_update
BEFORE UPDATE ON trade_review_versions
BEGIN
    SELECT RAISE(ABORT, 'trade_review_versions is append-only');
END;

INSERT INTO trade_review_versions (portfolio_id, trade_id, version, playbook_id,
                                   followed_plan, review, tags_json, mistakes_json,
                                   saved_by, saved_at)
SELECT a.portfolio_id, a.trade_id, 1, a.playbook_id, a.followed_plan, a.review,
       COALESCE((SELECT json_group_array(label) FROM (
           SELECT l.label FROM trade_labels l
            WHERE l.portfolio_id = a.portfolio_id AND l.trade_id = a.trade_id
              AND l.kind = 'tag' ORDER BY l.label)), '[]'),
       COALESCE((SELECT json_group_array(label) FROM (
           SELECT l.label FROM trade_labels l
            WHERE l.portfolio_id = a.portfolio_id AND l.trade_id = a.trade_id
              AND l.kind = 'mistake' ORDER BY l.label)), '[]'),
       a.updated_by, a.updated_at
  FROM trade_annotations a
 WHERE NOT EXISTS (SELECT 1 FROM trade_review_versions v
                    WHERE v.portfolio_id = a.portfolio_id AND v.trade_id = a.trade_id);
