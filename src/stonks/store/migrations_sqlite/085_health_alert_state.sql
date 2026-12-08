-- The last health alert (REQ-OPS-HLT-16, REQ-OPS-HLT-21). One row while
-- checks fail: the failing checks it named, as a JSON list of
-- [name, detail], and when it was sent. The same failures alert again only
-- after a day; a clear deletes the row and sends one "recovered" message.
-- `production/health.py` `notify_health_change` is the only writer.
CREATE TABLE IF NOT EXISTS health_alert_state (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    failures    TEXT NOT NULL,
    alerted_at  TEXT NOT NULL
);
