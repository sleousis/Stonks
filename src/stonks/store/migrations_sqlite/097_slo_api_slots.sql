-- API availability readings for the service levels (REQ-OPS-PERF-6,
-- docs/slo.md). One row per five minutes of market hours: how many of the
-- scheduler's probes the API answered. A missing row inside market hours
-- means nothing was running to read it, and counts as down.
CREATE TABLE IF NOT EXISTS slo_api_slots (
    slot   TEXT PRIMARY KEY,                         -- slot start, ISO-8601 UTC
    ok     INTEGER NOT NULL DEFAULT 0 CHECK (ok >= 0),
    failed INTEGER NOT NULL DEFAULT 0 CHECK (failed >= 0)
) WITHOUT ROWID;

-- The alert delivery service level reads a quarter of deliveries by age.
CREATE INDEX IF NOT EXISTS idx_deliveries_created ON notification_deliveries(created_at);
