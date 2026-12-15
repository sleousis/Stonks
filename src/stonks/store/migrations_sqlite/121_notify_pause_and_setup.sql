-- two-way: the old version ignores the columns.
-- Pause and first-time setup for notifications.
--
-- 1. notification_settings.paused_until: the person paused every alert
--    that is not high urgency until this instant (ISO-8601 UTC). NULL means
--    not paused. While paused, an alert reaches the Inbox only
--    (REQ-NOTIF-PREF-10). "Until I resume" is stored as 9999-12-31.
-- 2. notification_settings.setup_dismissed_at: when the person skipped the
--    one-time "where should alerts reach you" card (REQ-NOTIF-PREF-13).
ALTER TABLE notification_settings ADD COLUMN paused_until TEXT;
ALTER TABLE notification_settings ADD COLUMN setup_dismissed_at TEXT;
