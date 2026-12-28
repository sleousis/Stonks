-- Checks of crypto exchange connections (REQ-LEAD-COIN-7 to -9).
--
-- connection_key_checks: what a connection's key may do, one row each time
-- the exchange was asked. `ok`: it cannot move money out. `withdraw`: it
-- can, so no new order goes out. `unanswered`: the exchange did not say.
-- `undocumented`: the exchange documents no way to ask, so the trader
-- confirms it. `remove_json` holds the permissions to remove, in the words
-- of the exchange's page. No row holds a key.
--
-- withdrawal_confirmations: the trader's written word that withdrawal is
-- off for a key whose exchange documents no way to ask.
--
-- exchange_register_checks: whether an exchange's legal entity was in the
-- EU register of crypto firms, one row per reading. `unread`: the register
-- could not be read.
--
-- Rows are never changed. A connection's rows go with the connection.
CREATE TABLE IF NOT EXISTS connection_key_checks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id    TEXT NOT NULL REFERENCES broker_connections(id) ON DELETE CASCADE,
    checked_at       TEXT NOT NULL,                  -- ISO-8601 UTC
    outcome          TEXT NOT NULL
                     CHECK (outcome IN ('ok', 'withdraw', 'unanswered', 'undocumented')),
    permissions_json TEXT NOT NULL DEFAULT '[]',
    remove_json      TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_connection_key_checks
    ON connection_key_checks (connection_id, id);

CREATE TABLE IF NOT EXISTS withdrawal_confirmations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id TEXT NOT NULL REFERENCES broker_connections(id) ON DELETE CASCADE,
    user_id       TEXT NOT NULL,
    statement     TEXT NOT NULL CHECK (length(trim(statement)) > 0),
    confirmed_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_withdrawal_confirmations
    ON withdrawal_confirmations (connection_id, id);

CREATE TABLE IF NOT EXISTS exchange_register_checks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange      TEXT NOT NULL,
    lei           TEXT NOT NULL,
    checked_at    TEXT NOT NULL,
    outcome       TEXT NOT NULL CHECK (outcome IN ('listed', 'left', 'unread')),
    register_date TEXT,                              -- when the register was last updated
    detail        TEXT
);

CREATE INDEX IF NOT EXISTS idx_exchange_register_checks
    ON exchange_register_checks (exchange, id);

CREATE TRIGGER IF NOT EXISTS connection_key_checks_no_update
BEFORE UPDATE ON connection_key_checks
BEGIN
    SELECT RAISE(ABORT, 'connection_key_checks is append-only');
END;

CREATE TRIGGER IF NOT EXISTS withdrawal_confirmations_no_update
BEFORE UPDATE ON withdrawal_confirmations
BEGIN
    SELECT RAISE(ABORT, 'withdrawal_confirmations is append-only');
END;

CREATE TRIGGER IF NOT EXISTS exchange_register_checks_no_update
BEFORE UPDATE ON exchange_register_checks
BEGIN
    SELECT RAISE(ABORT, 'exchange_register_checks is append-only');
END;
-- two-way: new tables, the old version ignores them.
