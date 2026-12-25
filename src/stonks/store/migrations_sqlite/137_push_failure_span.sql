-- When a push device was first and last refused by the push service since its
-- last delivery that worked. notify/webpush.py turns a device off only when the
-- refusals span a minimum time.
ALTER TABLE push_subscriptions ADD COLUMN first_failure_at TEXT;
ALTER TABLE push_subscriptions ADD COLUMN last_failure_at TEXT;

-- The counts so far include network outages, which say nothing about a device.
UPDATE push_subscriptions SET failure_count = 0 WHERE revoked_at IS NULL;
