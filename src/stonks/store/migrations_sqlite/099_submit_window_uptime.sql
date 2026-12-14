-- Gateway uptime per submit window (REQ-EXEC-STAGE-6). The broker_health
-- job counts each check it takes inside a submit window here, one row per
-- portfolio, gateway and session. A window is up when every check in it
-- found the gateway connected, logged in and on the right account.
-- `production/live/uptime.py` is the only writer.
CREATE TABLE IF NOT EXISTS live_submit_window_checks (
    portfolio_id   TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    gateway        TEXT NOT NULL CHECK (length(trim(gateway)) > 0),
    session_date   TEXT NOT NULL,
    checks         INTEGER NOT NULL DEFAULT 0 CHECK (checks >= 0),
    ok_checks      INTEGER NOT NULL DEFAULT 0 CHECK (ok_checks >= 0 AND ok_checks <= checks),
    -- the last fault seen in the window, or NULL when every check was good
    last_fault     TEXT,
    first_check_at TEXT NOT NULL,
    last_check_at  TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, gateway, session_date)
);
