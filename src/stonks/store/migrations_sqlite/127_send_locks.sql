-- One sender per portfolio at a time (production.send_lock). A row is a
-- lease: the submit pass holds it while it sends, and the kill switch takes
-- it to wait for a send in flight before it sweeps again. A lease past
-- expires_at is stale (its holder died) and the next taker replaces it.
CREATE TABLE send_locks (
    portfolio_id TEXT PRIMARY KEY,
    holder TEXT NOT NULL,
    acquired_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
