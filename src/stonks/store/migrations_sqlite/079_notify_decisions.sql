-- The owner's notification decisions of 2026-12-06.
--
-- 1. Two new notification categories: briefing (the assistant's morning
--    note, apart from system alerts, REQ-NOTIF-ROUTE-14) and fill (an order
--    filled on a real-money portfolio, REQ-NOTIF-TRADE-6). The CHECK lists
--    are rebuilt the way 051 rebuilt them: alerts, notification_outbox,
--    notification_deliveries and notification_prefs keep their rows, ids,
--    indexes and AUTOINCREMENT counters.
-- 2. alerts.cleared_at: a person cleared the row from their own feed. The
--    row stays (the audit trail keeps its copy) until retention prunes it
--    (REQ-NOTIF-DELIV-9).
-- 3. notification_settings.webhook_secret: the per-person key each webhook
--    request is signed with (HMAC-SHA256, REQ-NOTIF-MAIL-5).
-- 4. price_alert_rules.trigger_mode, cooldown_hours and expires_on: a new
--    rule fires once and then turns itself off; "every" waits a cooldown
--    between firings; an end date stops the checks (REQ-NOTIF-PRICE-8).
--    Rules made before this keep firing every time, as they did.
--
-- two-way: the rebuilt tables keep every row, id and counter.

CREATE TEMP TABLE _seq_073 AS
    SELECT name, seq FROM sqlite_sequence
     WHERE name IN ('alerts', 'notification_outbox', 'notification_deliveries');
CREATE TEMP TABLE _outbox_073 AS SELECT * FROM notification_outbox;
CREATE TEMP TABLE _deliveries_073 AS SELECT * FROM notification_deliveries;

DROP INDEX IF EXISTS idx_deliveries_due;
DROP INDEX IF EXISTS idx_deliveries_user;
DROP INDEX IF EXISTS ux_outbox_user_dedupe;
DROP INDEX IF EXISTS idx_outbox_user;
DROP INDEX IF EXISTS idx_alerts_level;
DROP INDEX IF EXISTS idx_alerts_user;
DROP INDEX IF EXISTS ux_notification_prefs;

DROP TABLE notification_deliveries;
DROP TABLE notification_outbox;

-- ---- alerts (the in-app feed) ---------------------------------------------
CREATE TABLE alerts_073 (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    level        TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    title        TEXT NOT NULL,
    message      TEXT NOT NULL,
    context_json TEXT NOT NULL DEFAULT '{}',   -- JSON object: Notification.fields
    created_at   TEXT NOT NULL,                -- ISO-8601 UTC
    user_id      TEXT REFERENCES users(id),    -- NULL = audience "admins"
    category     TEXT CHECK (category IS NULL OR category IN
                    ('signal', 'order', 'risk', 'system', 'price_alert', 'event_alert',
                     'screen_alert', 'briefing', 'fill')),
    dedupe_key   TEXT,
    read_at      TEXT,
    cleared_at   TEXT                          -- the person cleared it from their feed
);

INSERT INTO alerts_073 (id, level, title, message, context_json, created_at, user_id,
    category, dedupe_key, read_at)
SELECT id, level, title, message, context_json, created_at, user_id, category, dedupe_key,
    read_at
FROM alerts;

DROP TABLE alerts;
ALTER TABLE alerts_073 RENAME TO alerts;

CREATE INDEX IF NOT EXISTS idx_alerts_level ON alerts(level, id);
CREATE INDEX IF NOT EXISTS idx_alerts_user ON alerts(user_id, id);

-- ---- outbox ---------------------------------------------------------------
CREATE TABLE notification_outbox (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category      TEXT NOT NULL CHECK (category IN
                     ('signal', 'order', 'risk', 'system', 'price_alert', 'event_alert',
                     'screen_alert', 'briefing', 'fill')),
    level         TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    urgency       TEXT NOT NULL CHECK (urgency IN ('low', 'normal', 'high')),
    title         TEXT NOT NULL,
    body          TEXT NOT NULL,
    deep_link     TEXT,                              -- app-relative path, e.g. /signals
    strategy_id   TEXT,
    portfolio_id  TEXT,
    dedupe_key    TEXT,                              -- NULL = never deduplicated
    -- 1 while the key blocks repeats; the router sets 0 once the dedupe
    -- window has passed, so the same key can fire again.
    dedupe_active INTEGER NOT NULL DEFAULT 1 CHECK (dedupe_active IN (0, 1)),
    alert_id      INTEGER REFERENCES alerts(id),      -- the in-app feed row
    created_at    TEXT NOT NULL                      -- ISO-8601 UTC
);

INSERT INTO notification_outbox (id, user_id, category, level, urgency, title, body, deep_link,
    strategy_id, portfolio_id, dedupe_key, dedupe_active, alert_id, created_at)
SELECT id, user_id, category, level, urgency, title, body, deep_link, strategy_id,
    portfolio_id, dedupe_key, dedupe_active, alert_id, created_at
FROM _outbox_073;

CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_user_dedupe
    ON notification_outbox(user_id, dedupe_key)
    WHERE dedupe_key IS NOT NULL AND dedupe_active = 1;
CREATE INDEX IF NOT EXISTS idx_outbox_user ON notification_outbox(user_id, id);

-- ---- deliveries (unchanged, rebuilt only because the outbox was) ----------
CREATE TABLE notification_deliveries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    notification_id INTEGER NOT NULL REFERENCES notification_outbox(id) ON DELETE CASCADE,
    user_id         TEXT NOT NULL,
    channel         TEXT NOT NULL,
    target_id       TEXT NOT NULL DEFAULT '',        -- push_subscriptions.id, or '' for one-target channels
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'deferred', 'sending', 'sent', 'failed',
                                      'dead', 'skipped')),
    attempts        INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    deferred        INTEGER NOT NULL DEFAULT 0 CHECK (deferred IN (0, 1)),  -- held by quiet hours
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT,                            -- redacted
    sent_at         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    claimed_by      TEXT,                            -- the worker holding it (057)
    UNIQUE (notification_id, channel, target_id)
);

INSERT INTO notification_deliveries (id, notification_id, user_id, channel, target_id, status,
    attempts, deferred, next_attempt_at, last_error, sent_at, created_at, updated_at, claimed_by)
SELECT id, notification_id, user_id, channel, target_id, status, attempts, deferred,
    next_attempt_at, last_error, sent_at, created_at, updated_at, claimed_by
FROM _deliveries_073;

CREATE INDEX IF NOT EXISTS idx_deliveries_due
    ON notification_deliveries(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_deliveries_user ON notification_deliveries(user_id, id);

-- ---- preferences ----------------------------------------------------------
CREATE TABLE notification_prefs_073 (
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category    TEXT NOT NULL CHECK (category IN
                   ('signal', 'order', 'risk', 'system', 'price_alert', 'event_alert',
                     'screen_alert', 'briefing', 'fill')),
    strategy_id TEXT,
    channel     TEXT NOT NULL,
    enabled     INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    updated_at  TEXT NOT NULL
);

INSERT INTO notification_prefs_073 (user_id, category, strategy_id, channel, enabled, updated_at)
SELECT user_id, category, strategy_id, channel, enabled, updated_at FROM notification_prefs;

DROP TABLE notification_prefs;
ALTER TABLE notification_prefs_073 RENAME TO notification_prefs;

CREATE UNIQUE INDEX IF NOT EXISTS ux_notification_prefs
    ON notification_prefs(user_id, category, COALESCE(strategy_id, ''), channel);

-- ---- AUTOINCREMENT counters -----------------------------------------------
DELETE FROM sqlite_sequence
 WHERE name IN ('alerts', 'notification_outbox', 'notification_deliveries');
INSERT INTO sqlite_sequence (name, seq) SELECT name, seq FROM _seq_073;

DROP TABLE _seq_073;
DROP TABLE _outbox_073;
DROP TABLE _deliveries_073;

-- A person who turned a channel off for system alerts had briefings off
-- there too, and one who turned it off for orders would not expect fills:
-- the new categories start from those choices.
INSERT OR IGNORE INTO notification_prefs (user_id, category, strategy_id, channel, enabled,
    updated_at)
SELECT user_id, 'briefing', strategy_id, channel, enabled, updated_at
  FROM notification_prefs WHERE category = 'system';
INSERT OR IGNORE INTO notification_prefs (user_id, category, strategy_id, channel, enabled,
    updated_at)
SELECT user_id, 'fill', strategy_id, channel, enabled, updated_at
  FROM notification_prefs WHERE category = 'order';

-- ---- webhook signing secret -------------------------------------------------
ALTER TABLE notification_settings ADD COLUMN webhook_secret TEXT;

-- ---- price alert trigger mode -------------------------------------------------
ALTER TABLE price_alert_rules ADD COLUMN trigger_mode TEXT NOT NULL DEFAULT 'once'
    CHECK (trigger_mode IN ('once', 'every'));
ALTER TABLE price_alert_rules ADD COLUMN cooldown_hours INTEGER
    CHECK (cooldown_hours IS NULL OR cooldown_hours >= 0);
ALTER TABLE price_alert_rules ADD COLUMN expires_on TEXT;   -- ISO date, last day checked
UPDATE price_alert_rules SET trigger_mode = 'every';
