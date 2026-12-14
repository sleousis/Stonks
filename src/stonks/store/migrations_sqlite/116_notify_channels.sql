-- Notification comforts: daily summaries, mutes, resends and the /link limit.
--
-- 1. notification_digest_prefs: the categories a person gets as one daily
--    summary (REQ-NOTIF-PREF-12). notification_settings.digest_at is the
--    local time it goes out (NULL: the default).
-- 2. notification_digest_queue: what waits for the next summary. A row goes
--    when its summary is queued. notification_id has no foreign key, so a
--    later rebuild of notification_outbox does not empty the queue.
-- 3. notification_mutes: a strategy a person muted, until when
--    (REQ-NOTIF-TG-11).
-- 4. notification_resends: when a person last sent a dead delivery again,
--    the one a minute limit (REQ-NOTIF-OPS-7).
-- 5. telegram_link_failures: wrong /link codes per chat (REQ-NOTIF-TG-15).

CREATE TABLE IF NOT EXISTS notification_digest_prefs (
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category   TEXT NOT NULL,
    enabled    INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, category)
);

ALTER TABLE notification_settings ADD COLUMN digest_at TEXT;   -- HH:MM, users.timezone

CREATE TABLE IF NOT EXISTS notification_digest_queue (
    notification_id INTEGER PRIMARY KEY,             -- notification_outbox.id
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category        TEXT NOT NULL,
    created_at      TEXT NOT NULL                    -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_digest_queue_user
    ON notification_digest_queue(user_id, category, created_at);

CREATE TABLE IF NOT EXISTS notification_mutes (
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    strategy_id TEXT NOT NULL,
    until       TEXT NOT NULL,                       -- ISO-8601 UTC
    created_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, strategy_id)
);

CREATE TABLE IF NOT EXISTS notification_resends (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    last_at TEXT NOT NULL                            -- ISO-8601 UTC
);

CREATE TABLE IF NOT EXISTS telegram_link_failures (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id   TEXT NOT NULL,
    failed_at TEXT NOT NULL                          -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_telegram_link_failures
    ON telegram_link_failures(chat_id, failed_at);
