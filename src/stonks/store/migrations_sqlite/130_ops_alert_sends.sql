-- Ops alerts sent per channel (REQ-OPS-HLT-15). One row per alert a
-- sending backend (webhook, outbox) was asked to send: `sent`, held back as
-- a `repeat` of the same problem within the hour, `folded` into a burst, or
-- the burst's one `summary`. `notify/ops_limit.py` is the only writer and
-- deletes rows older than a day. The alerts feed (`alerts`) keeps every
-- alert either way.
CREATE TABLE IF NOT EXISTS ops_alert_sends (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    channel    TEXT NOT NULL,
    alert_key  TEXT NOT NULL,
    outcome    TEXT NOT NULL CHECK (outcome IN ('sent', 'repeat', 'folded', 'summary')),
    at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ops_alert_sends_channel ON ops_alert_sends(channel, at);
