-- The order messages sent to an IBKR account (REQ-EXEC-BRK-16).
--
-- broker_order_messages holds one row per order message Stonks sent
-- ('submitted', 'cancelled') and one row per order that filled
-- ('executed', once per order and day however many executions it took).
-- Per account and day they give IBKR's Order Efficiency Ratio:
-- (submitted + cancelled) / (executed + 1). A changed order is a cancel
-- and a new order in Stonks, so it counts as two messages.
--
-- account is the account id's letter prefix and a short hash, never the
-- id. day is the New York date of the message.

CREATE TABLE IF NOT EXISTS broker_order_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    gateway    TEXT NOT NULL,
    account    TEXT NOT NULL,
    day        TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('submitted', 'cancelled', 'executed')),
    ref        TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_broker_order_messages_day
    ON broker_order_messages(gateway, day, account, kind);

CREATE UNIQUE INDEX IF NOT EXISTS idx_broker_order_messages_executed
    ON broker_order_messages(gateway, account, day, ref) WHERE kind = 'executed';
