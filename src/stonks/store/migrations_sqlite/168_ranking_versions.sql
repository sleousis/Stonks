-- two-way: the old version ignores the column and the table, and the
-- triggers number the edits it saves.
-- Every edit of a ranking system's tree is a new numbered version
-- (REQ-LEAD-RANK-6). ranking_systems holds the current one, ranking_versions
-- every one. The triggers write them, so no edit can be saved without its
-- version. A rename is no edit.
ALTER TABLE ranking_systems ADD COLUMN version INTEGER NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS ranking_versions (
    ranking_id TEXT NOT NULL REFERENCES ranking_systems(id) ON DELETE CASCADE,
    version    INTEGER NOT NULL,
    spec_json  TEXT NOT NULL,                   -- a RankingSpec
    created_at TEXT NOT NULL,
    PRIMARY KEY (ranking_id, version)
);

INSERT OR IGNORE INTO ranking_versions (ranking_id, version, spec_json, created_at)
SELECT id, 1, spec_json, updated_at FROM ranking_systems;

CREATE TRIGGER IF NOT EXISTS ranking_versions_first
AFTER INSERT ON ranking_systems
BEGIN
    INSERT INTO ranking_versions (ranking_id, version, spec_json, created_at)
    VALUES (NEW.id, NEW.version, NEW.spec_json, NEW.created_at);
END;

CREATE TRIGGER IF NOT EXISTS ranking_versions_next
AFTER UPDATE OF spec_json ON ranking_systems
WHEN NEW.spec_json IS NOT OLD.spec_json
BEGIN
    UPDATE ranking_systems SET version = OLD.version + 1 WHERE id = NEW.id;
    INSERT INTO ranking_versions (ranking_id, version, spec_json, created_at)
    VALUES (NEW.id, OLD.version + 1, NEW.spec_json, NEW.updated_at);
END;

CREATE TRIGGER IF NOT EXISTS ranking_versions_no_update
BEFORE UPDATE ON ranking_versions
BEGIN
    SELECT RAISE(ABORT, 'a version of a ranking system is never changed');
END;
