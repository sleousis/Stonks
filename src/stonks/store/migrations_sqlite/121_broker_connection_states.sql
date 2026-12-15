-- two-way: the old version ignores the column and the table.
-- When a sync of this connection began, NULL once it finished
-- (REQ-EXEC-CONN-12). A start left behind by a crash stops counting after a
-- few minutes, so a connection never reads as syncing for good.
ALTER TABLE broker_connections ADD COLUMN sync_started_at TEXT;

-- A person's own IBKR login on a spare gateway the admin prepared
-- (REQ-EXEC-CONN-10). Written only by `connections/gateway_claims.py`. The
-- login itself is never here: it lives in the gateway's secret files.
-- A gateway is claimed once. `released_at` ends the claim and keeps the
-- row, so a container that may still hold one person's login is never
-- handed to another.
CREATE TABLE IF NOT EXISTS gateway_claims (
    gateway     TEXT PRIMARY KEY,            -- [brokers.ibkr.gateways.<name>]
    user_id     TEXT NOT NULL REFERENCES users(id),
    account_id  TEXT NOT NULL,               -- the IBKR account, checked on every connect
    claimed_at  TEXT NOT NULL,
    released_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_gateway_claims_user ON gateway_claims(user_id);
