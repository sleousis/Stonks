-- two-way: the old version never reads the table.
-- Who last changed each stored universe, and when (REQ-UNIV-SET-17). The
-- audit log keeps every change; this is the newest one per universe, so the
-- universe list never scans that log. A universe stored before owners
-- existed may have a row here and none in universe_access.
-- `app/universe_access.py` is the only writer.
CREATE TABLE IF NOT EXISTS universe_changes (
    universe_id TEXT PRIMARY KEY,
    changed_by  TEXT NOT NULL CHECK (length(trim(changed_by)) > 0),
    changed_at  TEXT NOT NULL
);

-- The changes already in the audit log.
INSERT OR IGNORE INTO universe_changes (universe_id, changed_by, changed_at)
SELECT a.target_id, a.actor, a.created_at FROM audit_log a
WHERE a.id IN (
    SELECT MAX(id) FROM audit_log
    WHERE target_kind = 'universe' AND target_id IS NOT NULL
      AND action IN ('universe.created', 'universe.updated', 'universe.shared',
                     'universe.unshared')
    GROUP BY target_id
);
