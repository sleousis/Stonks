-- Options strategies that run each day (REQ-LEAD-OPT-1 to -4).
--
-- option_strategy_runs: one options strategy on one portfolio, on paper
-- (a simulated portfolio) or with real money (a broker portfolio). A
-- portfolio runs one at a time. `fingerprint` names the strategy with its
-- settings and underlyings, so a paper run, a backtest and a real run of
-- the same thing can be matched.
--
-- option_strategy_days: what each day of a run did. Only `ok` days (every
-- underlying had real stored quotes) count toward the 20 paper days.
--
-- option_strategy_combos: every order a run asked for, with its worst loss
-- known before entry. The leg orders are `<combo_id>:<n>`.
--
-- option_backtests: every validated options backtest, kept after its job
-- is gone. `synthetic`: some of its quotes were made up.
--
-- option_documents: whether a key information document is known for buying
-- options on an underlying in a portfolio (EU and UK retail). The trader
-- records it. A broker's refusal is read from the order ledger.
--
-- Days, combos, backtests and documents are never changed.
CREATE TABLE IF NOT EXISTS option_strategy_runs (
    id               TEXT PRIMARY KEY,                -- osr_<hex>
    portfolio_id     TEXT NOT NULL REFERENCES portfolios(id),
    strategy         TEXT NOT NULL,
    params_json      TEXT NOT NULL,
    underlyings_json TEXT NOT NULL,
    fingerprint      TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'stopped')),
    reason           TEXT,
    started_at       TEXT NOT NULL,
    started_by       TEXT NOT NULL,
    stopped_at       TEXT,
    stopped_by       TEXT,
    stop_reason      TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_option_strategy_runs_running
    ON option_strategy_runs (portfolio_id) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS idx_option_strategy_runs_fingerprint
    ON option_strategy_runs (fingerprint);

CREATE TABLE IF NOT EXISTS option_strategy_days (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT NOT NULL REFERENCES option_strategy_runs(id),
    as_of       TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('ok', 'no_quotes', 'synthetic', 'error')),
    orders      INTEGER NOT NULL DEFAULT 0,           -- option orders asked for
    filled      INTEGER NOT NULL DEFAULT 0,           -- orders of the day before that filled
    equity      REAL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    recorded_at TEXT NOT NULL,
    UNIQUE (run_id, as_of)
);

CREATE TABLE IF NOT EXISTS option_strategy_combos (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id            TEXT NOT NULL REFERENCES option_strategy_runs(id),
    portfolio_id      TEXT NOT NULL REFERENCES portfolios(id),
    combo_id          TEXT NOT NULL,
    group_id          TEXT NOT NULL,
    structure         TEXT NOT NULL,
    underlying        TEXT NOT NULL,
    effect            TEXT NOT NULL CHECK (effect IN ('open', 'close')),
    decided_on        TEXT NOT NULL,
    first_expiry      TEXT,                           -- NULL: shares only
    max_loss          REAL,                           -- NULL on a close
    max_loss_currency TEXT,
    max_loss_eur      REAL,
    covered_by        TEXT CHECK (covered_by IS NULL OR covered_by IN ('cash', 'shares')),
    created_at        TEXT NOT NULL,
    UNIQUE (portfolio_id, combo_id)
);

CREATE INDEX IF NOT EXISTS idx_option_strategy_combos_run ON option_strategy_combos (run_id, id);

CREATE TABLE IF NOT EXISTS option_backtests (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint      TEXT NOT NULL,
    strategy         TEXT NOT NULL,
    params_json      TEXT NOT NULL,
    underlyings_json TEXT NOT NULL,
    start_date       TEXT NOT NULL,
    end_date         TEXT NOT NULL,
    verdict          TEXT NOT NULL CHECK (verdict IN ('passed', 'failed')),
    synthetic        INTEGER NOT NULL CHECK (synthetic IN (0, 1)),
    -- days with real stored quotes, of the underlying with the fewest
    real_quote_days  INTEGER NOT NULL,
    sources_json     TEXT NOT NULL DEFAULT '[]',
    sharpe           REAL,
    final_return     REAL,
    owner_id         TEXT,
    job_id           TEXT,
    created_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_option_backtests_fingerprint
    ON option_backtests (fingerprint, id);

CREATE TABLE IF NOT EXISTS option_documents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    underlying   TEXT NOT NULL,
    known        INTEGER NOT NULL CHECK (known IN (0, 1)),
    note         TEXT NOT NULL CHECK (length(trim(note)) > 0),
    recorded_at  TEXT NOT NULL,
    recorded_by  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_option_documents
    ON option_documents (portfolio_id, underlying, id);

CREATE TRIGGER IF NOT EXISTS option_strategy_days_no_update
BEFORE UPDATE ON option_strategy_days
BEGIN
    SELECT RAISE(ABORT, 'option_strategy_days is append-only');
END;

CREATE TRIGGER IF NOT EXISTS option_strategy_days_no_delete
BEFORE DELETE ON option_strategy_days
BEGIN
    SELECT RAISE(ABORT, 'option_strategy_days is append-only');
END;

CREATE TRIGGER IF NOT EXISTS option_strategy_combos_no_update
BEFORE UPDATE ON option_strategy_combos
BEGIN
    SELECT RAISE(ABORT, 'option_strategy_combos is append-only');
END;

CREATE TRIGGER IF NOT EXISTS option_strategy_combos_no_delete
BEFORE DELETE ON option_strategy_combos
BEGIN
    SELECT RAISE(ABORT, 'option_strategy_combos is append-only');
END;

CREATE TRIGGER IF NOT EXISTS option_backtests_no_update
BEFORE UPDATE ON option_backtests
BEGIN
    SELECT RAISE(ABORT, 'option_backtests is append-only');
END;

CREATE TRIGGER IF NOT EXISTS option_backtests_no_delete
BEFORE DELETE ON option_backtests
BEGIN
    SELECT RAISE(ABORT, 'option_backtests is append-only');
END;

CREATE TRIGGER IF NOT EXISTS option_documents_no_update
BEFORE UPDATE ON option_documents
BEGIN
    SELECT RAISE(ABORT, 'option_documents is append-only');
END;

CREATE TRIGGER IF NOT EXISTS option_documents_no_delete
BEFORE DELETE ON option_documents
BEGIN
    SELECT RAISE(ABORT, 'option_documents is append-only');
END;
