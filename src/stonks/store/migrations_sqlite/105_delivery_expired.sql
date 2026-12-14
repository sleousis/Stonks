-- Delivery rules (REQ-NOTIF-DELIV-7, REQ-NOTIF-OPS-2).
--
-- 1. A delivery can end expired: its notification grew older than its
--    category's TTL, so no channel sends it. Cancelled is the status of a
--    row that may no longer go out (REQ-NOTIF-DELIV-11). SQLite cannot
--    change a CHECK, so notification_deliveries is rebuilt: rows, ids,
--    indexes and the AUTOINCREMENT counter stay. Nothing references it.
-- 2. notification_heartbeat: when a delivery worker last ran, one row.
--
-- two-way: the rebuilt table keeps every row, id and counter.

CREATE TEMP TABLE _seq_105 AS
    SELECT name, seq FROM sqlite_sequence WHERE name = 'notification_deliveries';

CREATE TABLE notification_deliveries_105 (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    notification_id INTEGER NOT NULL REFERENCES notification_outbox(id) ON DELETE CASCADE,
    user_id         TEXT NOT NULL,
    channel         TEXT NOT NULL,
    target_id       TEXT NOT NULL DEFAULT '',        -- push_subscriptions.id, or '' for one-target channels
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'deferred', 'sending', 'sent', 'failed',
                                      'dead', 'skipped', 'cancelled', 'expired')),
    attempts        INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    deferred        INTEGER NOT NULL DEFAULT 0 CHECK (deferred IN (0, 1)),  -- held by quiet hours
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT,                            -- redacted, or why it was not sent
    sent_at         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    claimed_by      TEXT,                            -- the worker holding it (057)
    UNIQUE (notification_id, channel, target_id)
);

INSERT INTO notification_deliveries_105 (id, notification_id, user_id, channel, target_id,
    status, attempts, deferred, next_attempt_at, last_error, sent_at, created_at, updated_at,
    claimed_by)
SELECT id, notification_id, user_id, channel, target_id, status, attempts, deferred,
    next_attempt_at, last_error, sent_at, created_at, updated_at, claimed_by
FROM notification_deliveries;

DROP INDEX IF EXISTS idx_deliveries_due;
DROP INDEX IF EXISTS idx_deliveries_user;
DROP TABLE notification_deliveries;
ALTER TABLE notification_deliveries_105 RENAME TO notification_deliveries;

CREATE INDEX IF NOT EXISTS idx_deliveries_due
    ON notification_deliveries(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_deliveries_user ON notification_deliveries(user_id, id);

DELETE FROM sqlite_sequence WHERE name IN ('notification_deliveries', 'notification_deliveries_105');
INSERT INTO sqlite_sequence (name, seq) SELECT name, seq FROM _seq_105;

DROP TABLE _seq_105;

CREATE TABLE notification_heartbeat (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    last_pass_at TEXT NOT NULL                       -- ISO-8601 UTC
);
