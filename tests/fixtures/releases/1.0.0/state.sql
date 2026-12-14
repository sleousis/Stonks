PRAGMA foreign_keys=OFF;
BEGIN;
CREATE TABLE schema_migrations ( version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE strategies (
    id            TEXT PRIMARY KEY,
    class_path    TEXT NOT NULL,              -- e.g. "stonks.strategies.value_screen:ValueScreen"
    params_json   TEXT NOT NULL,              -- frozen Params dict
    artifact_path TEXT,                       -- data/artifacts/<id>/; NULL for rule-based
    status        TEXT NOT NULL CHECK (status IN ('active', 'shadow', 'retired')),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE survival_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id  TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    test_id      TEXT NOT NULL,
    passed       INTEGER NOT NULL CHECK (passed IN (0, 1)),
    metrics_json TEXT NOT NULL,
    notes        TEXT,
    created_at   TEXT NOT NULL
);
CREATE TABLE tick_runs (
    id           TEXT PRIMARY KEY,            -- ulid
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT NOT NULL CHECK (status IN ('running', 'ok', 'partial', 'error')),
    summary_json TEXT
);
CREATE TABLE orders (
    client_id       TEXT PRIMARY KEY,         -- idempotency key; safe to resubmit
    tick_id         TEXT REFERENCES tick_runs(id),
    strategy_id     TEXT REFERENCES strategies(id),
    ticker          TEXT NOT NULL,
    side            TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity        REAL NOT NULL,
    order_type      TEXT NOT NULL CHECK (order_type IN ('market', 'limit', 'stop', 'stop_limit')),
    limit_price     REAL,
    status          TEXT NOT NULL CHECK (status IN ('pending', 'filled', 'partially_filled', 'rejected', 'cancelled')),
    broker_order_id TEXT,                     -- vendor-side id after placement
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
, status_reason TEXT, portfolio_id TEXT, decision_price REAL, decided_at TEXT, decision_context_json TEXT, expected_cost_bps REAL, benchmark_price REAL, post_close_price REAL, position_effect TEXT
    CHECK (position_effect IS NULL OR position_effect IN ('open', 'close')), origin TEXT NOT NULL DEFAULT 'strategy'
    CHECK (origin IN ('strategy', 'manual')), manual_reason TEXT, placed_by TEXT, replaces_client_id TEXT, broker_ref TEXT, stop_price REAL CHECK (stop_price IS NULL OR stop_price > 0), time_in_force TEXT
    CHECK (time_in_force IS NULL OR time_in_force IN ('day', 'gtc', 'opg', 'ioc')), outside_rth INTEGER NOT NULL DEFAULT 0
    CHECK (outside_rth IN (0, 1)), state TEXT
    CHECK (state IS NULL OR state IN ('pending', 'submitted', 'accepted', 'partially_filled',
                                      'filled', 'pending_cancel', 'cancelled', 'expired',
                                      'rejected', 'unknown')), oca_group TEXT, protective INTEGER NOT NULL DEFAULT 0
    CHECK (protective IN (0, 1)), exec_algo TEXT, parent_client_id TEXT);
CREATE TABLE fills (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_client_id TEXT NOT NULL REFERENCES orders(client_id),
    ticker          TEXT NOT NULL,
    quantity        REAL NOT NULL,
    price           REAL NOT NULL,
    fee             REAL NOT NULL DEFAULT 0,
    filled_at       TEXT NOT NULL
, portfolio_id TEXT, arrival_price REAL, broker_exec_id TEXT, fee_currency TEXT
    CHECK (fee_currency IS NULL OR length(fee_currency) = 3), fee_fx_rate REAL CHECK (fee_fx_rate IS NULL OR fee_fx_rate > 0));
CREATE TABLE portfolio_snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tick_id        TEXT REFERENCES tick_runs(id),
    taken_at       TEXT NOT NULL,
    cash           REAL NOT NULL,
    positions_json TEXT NOT NULL,             -- JSON: {ticker: quantity}
    total_value    REAL NOT NULL
, as_of TEXT, portfolio_id TEXT, source TEXT NOT NULL DEFAULT 'tick'
    CHECK (source IN ('tick', 'sync')));
CREATE TABLE shadow_portfolio_snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tick_id        TEXT NOT NULL REFERENCES tick_runs(id),
    strategy_id    TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    as_of          TEXT NOT NULL,             -- one virtual snapshot per strategy per day
    taken_at       TEXT NOT NULL,
    cash           REAL NOT NULL,
    positions_json TEXT NOT NULL,             -- JSON: {ticker: quantity}
    total_value    REAL NOT NULL,
    UNIQUE (strategy_id, as_of)
);
CREATE TABLE jobs (
    id               TEXT PRIMARY KEY,
    kind             TEXT NOT NULL,              -- e.g. backtest | lab_run | ingest | tick
    params_json      TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    progress         REAL NOT NULL DEFAULT 0,    -- 0..1
    progress_message TEXT,
    result_json      TEXT,
    error            TEXT,
    created_at       TEXT NOT NULL,
    started_at       TEXT,
    finished_at      TEXT
, owner_id TEXT, executor TEXT NOT NULL DEFAULT 'local', worker_id TEXT, heartbeat_at TEXT, cancel_requested_at TEXT, error_detail TEXT);
CREATE TABLE strategy_drafts (
    id                     TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,
    kind                   TEXT NOT NULL CHECK (kind IN ('rule', 'code')),
    spec_json              TEXT NOT NULL DEFAULT '{}',
    source_code            TEXT,
    status                 TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'registered')),
    registered_strategy_id TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL
, owner_id TEXT);
CREATE TABLE lab_runs (
    id             TEXT PRIMARY KEY,           -- lab_<utc timestamp>_<hex>, sortable
    strategy_class TEXT NOT NULL,              -- "module:Class"
    hypothesis     TEXT,                       -- recorded before tuning starts
    premortem      TEXT,
    tuner          TEXT,
    objective      TEXT,
    budget         INTEGER,
    seed           INTEGER,
    dataset_json   TEXT NOT NULL DEFAULT '{}', -- universe, windows, interval
    manifest_json  TEXT NOT NULL DEFAULT '{}', -- reproducibility manifest (BL-06)
    started_at     TEXT NOT NULL,              -- ISO-8601 UTC
    finished_at    TEXT,
    verdict        TEXT CHECK (verdict IS NULL OR verdict IN ('pass', 'fail', 'error'))
, family TEXT, error TEXT, error_detail TEXT, best_trial_index INTEGER, best_params_json TEXT, heartbeat_at TEXT);
CREATE TABLE lab_trials (
    run_id      TEXT NOT NULL REFERENCES lab_runs(id) ON DELETE CASCADE,
    trial_index INTEGER NOT NULL,
    params_json TEXT NOT NULL,
    score       REAL,                          -- NULL when the trial failed (NaN)
    n_bars      INTEGER,
    status      TEXT NOT NULL CHECK (status IN ('ok', 'failed')), seed INTEGER,
    PRIMARY KEY (run_id, trial_index)
);
CREATE TABLE status_changes (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id        TEXT,                -- NULL for book-wide interventions
    kind               TEXT NOT NULL DEFAULT 'status'
                       CHECK (kind IN ('status', 'risk_reset', 'manual_order', 'config')),
    from_status        TEXT,
    to_status          TEXT,
    actor              TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    reason             TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    override           INTEGER NOT NULL DEFAULT 0 CHECK (override IN (0, 1)),
    golive_passed      INTEGER CHECK (golive_passed IN (0, 1)),  -- NULL: no report
    golive_report_json TEXT,                                     -- JSON GoLiveReport
    created_at         TEXT NOT NULL,                            -- ISO-8601 UTC
    CHECK (kind <> 'status' OR (strategy_id IS NOT NULL AND to_status IS NOT NULL))
);
CREATE TABLE users (
    id              TEXT PRIMARY KEY,                   -- usr_<hex>
    kind            TEXT NOT NULL DEFAULT 'human' CHECK (kind IN ('human', 'service')),
    email           TEXT COLLATE NOCASE UNIQUE,         -- NULL until bootstrap sets it
    display_name    TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
    role            TEXT NOT NULL CHECK (role IN ('viewer', 'trader', 'admin')),
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    password_hash   TEXT,                               -- argon2id, step S2
    totp_secret_enc TEXT,                               -- sealed TOTP secret, step S2
    timezone        TEXT NOT NULL DEFAULT 'UTC',
    created_at      TEXT NOT NULL,                      -- ISO-8601 UTC
    last_login_at   TEXT, mfa_enrolled_at TEXT, totp_last_step INTEGER, password_changed_at TEXT, risk_policy_json TEXT NOT NULL DEFAULT '{}',
    -- Service accounts act in-process: no password, no second factor.
    CHECK (kind = 'human' OR (password_hash IS NULL AND totp_secret_enc IS NULL))
);
CREATE TABLE portfolios (
    id                   TEXT PRIMARY KEY,              -- pf_<hex>
    owner_id             TEXT NOT NULL REFERENCES users(id),
    name                 TEXT NOT NULL CHECK (length(trim(name)) > 0),
    kind                 TEXT NOT NULL CHECK (kind IN ('simulated', 'broker')),
    broker_connection_id TEXT,                          -- broker_connections (step S3)
    external_account_id  TEXT,
    base_currency        TEXT NOT NULL DEFAULT 'USD',
    initial_cash         REAL CHECK (initial_cash IS NULL OR initial_cash >= 0),  -- NULL = [production].initial_cash
    allow_short          INTEGER NOT NULL DEFAULT 0 CHECK (allow_short IN (0, 1)),
    universe             TEXT,                          -- JSON list; NULL = global universe
    risk_policy_json     TEXT NOT NULL DEFAULT '{}',    -- partial RiskPolicy, tighten only
    construction_json    TEXT NOT NULL DEFAULT '{}',    -- partial construction settings
    status               TEXT NOT NULL DEFAULT 'active'
                         CHECK (status IN ('active', 'paused', 'archived')),
    created_at           TEXT NOT NULL, paper_of TEXT REFERENCES portfolios(id), live_stage TEXT NOT NULL DEFAULT 'sim_paper'
    CHECK (live_stage IN ('sim_paper', 'broker_paper', 'live_small', 'live_scale')),
    UNIQUE (owner_id, name)
);
CREATE TABLE audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    actor        TEXT NOT NULL CHECK (length(trim(actor)) > 0),  -- "user:<id>" | "service:<name>"
    action       TEXT NOT NULL CHECK (length(trim(action)) > 0), -- e.g. subscription.mode
    target_kind  TEXT NOT NULL,
    target_id    TEXT,
    portfolio_id TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    ip           TEXT,
    created_at   TEXT NOT NULL
);
CREATE TABLE scheduled_runs (
    id            TEXT PRIMARY KEY,
    job_name      TEXT NOT NULL,
    action        TEXT NOT NULL,
    run_key       TEXT NOT NULL,
    scheduled_for TEXT NOT NULL,                 -- ISO-8601 UTC
    as_of         TEXT,                          -- the date the run is for
    status        TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'skipped', 'failed')),
    catch_up      INTEGER NOT NULL DEFAULT 0 CHECK (catch_up IN (0, 1)),
    actor         TEXT NOT NULL DEFAULT 'service:scheduler',
    instance_id   TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    detail_json   TEXT,
    error         TEXT,
    UNIQUE (job_name, run_key)
);
CREATE TABLE scheduler_instances (
    id           TEXT PRIMARY KEY,
    host         TEXT NOT NULL,
    pid          INTEGER NOT NULL,
    started_at   TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    stopped_at   TEXT
);
CREATE TABLE scheduler_deadline_alerts (
    job_name   TEXT NOT NULL,
    run_key    TEXT NOT NULL,
    alerted_at TEXT NOT NULL,
    PRIMARY KEY (job_name, run_key)
);
CREATE TABLE push_subscriptions (
    id              TEXT PRIMARY KEY,                -- psh_<hex>
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint        TEXT NOT NULL UNIQUE,            -- capability URL: never logged
    p256dh          TEXT NOT NULL,
    auth            TEXT NOT NULL,
    user_agent      TEXT,
    created_at      TEXT NOT NULL,
    last_success_at TEXT,
    failure_count   INTEGER NOT NULL DEFAULT 0 CHECK (failure_count >= 0),  -- consecutive
    revoked_at      TEXT,
    revoked_reason  TEXT                             -- user, gone, failures, replaced
);
CREATE TABLE notification_settings (
    user_id     TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    quiet_start TEXT CHECK (quiet_start IS NULL OR
                            (quiet_start GLOB '[0-2][0-9]:[0-5][0-9]' AND quiet_start < '24:00')),
    quiet_end   TEXT CHECK (quiet_end IS NULL OR
                            (quiet_end GLOB '[0-2][0-9]:[0-5][0-9]' AND quiet_end < '24:00')),
    webhook_url TEXT,
    updated_at  TEXT NOT NULL,
    CHECK ((quiet_start IS NULL) = (quiet_end IS NULL))
);
CREATE TABLE broker_connections (
    id                   TEXT PRIMARY KEY,              -- con_<hex>
    user_id              TEXT NOT NULL REFERENCES users(id),
    provider             TEXT NOT NULL,                 -- registry name (snaptrade, alpaca, ...)
    label                TEXT,
    status               TEXT NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending', 'active', 'error')),
    -- The provider-side user handle (SnapTrade userId). Not a secret.
    external_user_id     TEXT,
    -- Hosted-login callback: SHA-256 of the one-time state and its expiry.
    pending_state_hash   TEXT,
    pending_expires_at   TEXT,
    last_sync_at         TEXT,
    last_sync_status     TEXT CHECK (last_sync_status IS NULL
                                     OR last_sync_status IN ('ok', 'partial', 'error')),
    last_error           TEXT,                          -- redacted, never credentials
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    next_sync_at         TEXT,                          -- NULL = due now
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);
CREATE TABLE broker_credentials (
    connection_id TEXT PRIMARY KEY REFERENCES broker_connections(id) ON DELETE CASCADE,
    key_id        TEXT NOT NULL,                        -- master key that sealed it (rotation)
    ciphertext    TEXT NOT NULL,                        -- SecretBox token, bound to connection_id
    created_at    TEXT NOT NULL,
    rotated_at    TEXT
);
CREATE TABLE broker_accounts (
    connection_id       TEXT NOT NULL REFERENCES broker_connections(id) ON DELETE CASCADE,
    external_account_id TEXT NOT NULL,
    name                TEXT NOT NULL,
    institution         TEXT,
    number_mask         TEXT,                           -- last 4 characters only
    currency            TEXT NOT NULL DEFAULT 'USD',
    first_seen_at       TEXT NOT NULL,
    last_seen_at        TEXT NOT NULL,
    PRIMARY KEY (connection_id, external_account_id)
);
CREATE TABLE broker_positions (
    snapshot_id  INTEGER NOT NULL REFERENCES portfolio_snapshots(id) ON DELETE CASCADE,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    raw_symbol   TEXT NOT NULL,                         -- the provider's symbol
    ticker       TEXT,                                  -- NULL = not covered
    quantity     REAL NOT NULL,
    price        REAL,
    market_value REAL,
    currency     TEXT,
    description  TEXT,
    PRIMARY KEY (snapshot_id, raw_symbol)
);
CREATE TABLE broker_activities (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id        TEXT NOT NULL REFERENCES broker_connections(id) ON DELETE CASCADE,
    portfolio_id         TEXT REFERENCES portfolios(id),
    external_account_id  TEXT NOT NULL,
    provider_activity_id TEXT NOT NULL,
    kind                 TEXT NOT NULL CHECK (kind IN ('trade', 'dividend', 'interest', 'fee',
                                                       'deposit', 'withdrawal', 'split', 'other')),
    raw_symbol           TEXT,
    ticker               TEXT,                          -- NULL = not covered / no symbol
    quantity             REAL,                          -- signed: sells negative
    price                REAL,
    amount               REAL,
    fee                  REAL,
    currency             TEXT,
    trade_date           TEXT,
    settle_date          TEXT,
    description          TEXT,
    synced_at            TEXT NOT NULL, import_id TEXT,
    UNIQUE (connection_id, provider_activity_id)
);
CREATE TABLE position_attribution (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tick_id         TEXT NOT NULL REFERENCES tick_runs(id),
    portfolio_id    TEXT NOT NULL REFERENCES portfolios(id),
    as_of           TEXT NOT NULL,                    -- ISO date of the tick
    ticker          TEXT NOT NULL,
    strategy_id     TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    subscription_id TEXT REFERENCES subscriptions(id) ON DELETE SET NULL,
    quantity        REAL NOT NULL,                    -- position after the tick
    target_weight   REAL,                             -- the ticker's target; NULL unless 'target'
    weight_share    REAL NOT NULL,                    -- this strategy's share
    source          TEXT NOT NULL CHECK (source IN ('target', 'decision', 'carried')),
    created_at      TEXT NOT NULL,
    UNIQUE (portfolio_id, as_of, ticker, strategy_id)
);
CREATE TABLE sessions (
    id_hash         TEXT PRIMARY KEY,                   -- sha256 of the cookie value
    user_id         TEXT NOT NULL REFERENCES users(id),
    csrf_hash       TEXT NOT NULL,                      -- sha256 of the CSRF token
    created_at      TEXT NOT NULL,
    last_seen_at    TEXT NOT NULL,
    expires_at      TEXT NOT NULL,                      -- absolute limit
    mfa_verified_at TEXT,                               -- NULL = second factor still due
    ip              TEXT,
    user_agent      TEXT,
    revoked_at      TEXT
);
CREATE TABLE api_tokens (
    id           TEXT PRIMARY KEY,                      -- the <id> in stk_<id>_<secret>
    user_id      TEXT NOT NULL REFERENCES users(id),
    name         TEXT NOT NULL CHECK (length(trim(name)) > 0),
    token_hash   TEXT NOT NULL UNIQUE,                  -- sha256 of the whole token
    scopes       TEXT NOT NULL,                         -- JSON list: read, trade, lab, admin
    created_at   TEXT NOT NULL,
    last_used_at TEXT,
    expires_at   TEXT,                                  -- NULL = no expiry
    revoked_at   TEXT
, toolsets TEXT);
CREATE TABLE recovery_codes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT NOT NULL REFERENCES users(id),
    code_hash  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at    TEXT,
    UNIQUE (user_id, code_hash)
);
CREATE TABLE login_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT,
    ip         TEXT,
    stage      TEXT NOT NULL CHECK (stage IN ('password', 'mfa')),
    success    INTEGER NOT NULL CHECK (success IN (0, 1)),
    created_at TEXT NOT NULL
);
CREATE TABLE journal_notes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_client_id TEXT NOT NULL REFERENCES orders(client_id),
    portfolio_id    TEXT NOT NULL REFERENCES portfolios(id),
    author          TEXT NOT NULL CHECK (length(trim(author)) > 0),  -- "user:<id>" | "service:<name>"
    note            TEXT NOT NULL CHECK (length(trim(note)) > 0),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE corporate_action_ledger (
    portfolio_id    TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    ex_date         TEXT NOT NULL,                 -- ISO date
    kind            TEXT NOT NULL CHECK (kind IN ('split', 'dividend')),
    value           REAL NOT NULL,                 -- split ratio or cash per share
    quantity_before REAL NOT NULL,
    quantity_after  REAL NOT NULL,
    cash_delta      REAL NOT NULL,
    tick_id         TEXT,
    applied_at      TEXT NOT NULL,                 -- ISO-8601 UTC
    PRIMARY KEY (portfolio_id, ticker, ex_date, kind)
);
CREATE TABLE corporate_action_ledger_start (
    portfolio_id TEXT PRIMARY KEY,
    start_as_of  TEXT NOT NULL                     -- ISO date
);
CREATE TABLE risk_snapshots (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of               TEXT NOT NULL,
    tick_id             TEXT,
    portfolio_id        TEXT NOT NULL,
    strategy_id         TEXT NOT NULL DEFAULT '',
    value               REAL NOT NULL,
    exposures_json      TEXT NOT NULL DEFAULT '{}',
    sigma               REAL,
    var_95              REAL,
    var_99              REAL,
    es_95               REAL,
    es_99               REAL,
    observations        INTEGER NOT NULL DEFAULT 0,
    realized_return     REAL,
    pnl                 REAL,
    violation_95        INTEGER,
    violation_99        INTEGER,
    window_days         INTEGER NOT NULL DEFAULT 0,
    violations_95       INTEGER NOT NULL DEFAULT 0,
    violations_99       INTEGER NOT NULL DEFAULT 0,
    violation_ratio_95  REAL,
    violation_ratio_99  REAL,
    kupiec_p_95         REAL,
    kupiec_p_99         REAL,
    ir_short            REAL,
    ir_long             REAL,
    expected_ir         REAL,
    decay_days          INTEGER,
    decayed             INTEGER NOT NULL DEFAULT 0,
    decay_reason        TEXT,
    created_at          TEXT NOT NULL,
    UNIQUE (portfolio_id, strategy_id, as_of)
);
CREATE TABLE signals (
    as_of        TEXT NOT NULL,                  -- ISO date
    strategy_id  TEXT NOT NULL,
    ticker       TEXT NOT NULL,
    tick_id      TEXT NOT NULL,
    score        REAL,                           -- expected return; NULL: held by the model book, not scored
    rank         INTEGER,                        -- 1 = best score of the strategy that day
    model_weight REAL,                           -- weight in the model book after the tick; NULL: no model book
    PRIMARY KEY (as_of, strategy_id, ticker)
);
CREATE TABLE signal_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of       TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    ticker      TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('entry', 'exit', 'increase', 'decrease', 'risk')),
    tick_id     TEXT NOT NULL,
    strength    REAL,                            -- the score, or the model weight change
    reason_json TEXT NOT NULL DEFAULT '{}',      -- the strategy's explain() or the default reason
    created_at  TEXT NOT NULL,
    UNIQUE (as_of, strategy_id, ticker, kind)
);
CREATE TABLE portfolio_runs (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    tick_id                  TEXT NOT NULL,
    portfolio_id             TEXT NOT NULL,
    as_of                    TEXT NOT NULL,
    mode                     TEXT NOT NULL CHECK (mode IN ('legacy', 'paper', 'auto')),
    status                   TEXT NOT NULL
                             CHECK (status IN ('ok', 'partial', 'error', 'noop', 'paused')),
    orders_placed            INTEGER NOT NULL DEFAULT 0,
    fills                    INTEGER NOT NULL DEFAULT 0,
    orders_rejected          INTEGER NOT NULL DEFAULT 0,
    risk_breached            INTEGER NOT NULL DEFAULT 0 CHECK (risk_breached IN (0, 1)),
    halted                   TEXT CHECK (halted IS NULL OR halted IN ('buys', 'all')),
    error                    TEXT,
    paper_subscriptions_json TEXT NOT NULL DEFAULT '[]',
    auto_subscriptions_json  TEXT NOT NULL DEFAULT '[]',
    started_at               TEXT NOT NULL,
    finished_at              TEXT NOT NULL,
    UNIQUE (tick_id, portfolio_id)
);
CREATE TABLE financing_accruals (
    portfolio_id    TEXT PRIMARY KEY,
    accrued_through TEXT NOT NULL,                 -- ISO date
    updated_at      TEXT NOT NULL                  -- ISO-8601 UTC
);
CREATE TABLE financing_charges (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL,
    tick_id      TEXT,
    as_of        TEXT NOT NULL,                    -- ISO date
    ticker       TEXT,                             -- NULL for debit interest
    kind         TEXT NOT NULL CHECK (kind IN ('borrow_fee', 'debit_interest')),
    amount       REAL NOT NULL,
    days         INTEGER NOT NULL,
    recorded_at  TEXT NOT NULL                     -- ISO-8601 UTC
);
CREATE TABLE lab_workers (
    id              TEXT PRIMARY KEY,
    host            TEXT NOT NULL,
    pid             INTEGER NOT NULL,
    cpus            INTEGER NOT NULL,
    started_at      TEXT NOT NULL,
    heartbeat_at    TEXT NOT NULL,
    stopped_at      TEXT,
    current_job_id  TEXT,
    jobs_succeeded  INTEGER NOT NULL DEFAULT 0,
    jobs_failed     INTEGER NOT NULL DEFAULT 0,
    jobs_cancelled  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE onboarding_steps (
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    step       TEXT NOT NULL,
    state      TEXT NOT NULL CHECK (state IN ('done', 'skipped')),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, step)
);
CREATE TABLE onboarding_status (
    user_id      TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    dismissed_at TEXT
);
CREATE TABLE watchlists (
    id           TEXT PRIMARY KEY,                -- wl_<hex>
    owner_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    tickers_json TEXT NOT NULL DEFAULT '[]',      -- ordered, unique instrument ids
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    UNIQUE (owner_id, name)
);
CREATE TABLE price_alert_rules (
    id             TEXT PRIMARY KEY,                -- pal_<hex>
    owner_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name           TEXT,
    target_kind    TEXT NOT NULL CHECK (target_kind IN ('ticker', 'watchlist')),
    ticker         TEXT,
    watchlist_id   TEXT REFERENCES watchlists(id) ON DELETE CASCADE,
    condition      TEXT NOT NULL
                   CHECK (condition IN ('crosses_above', 'crosses_below', 'moves_pct')),
    level          REAL,
    pct            REAL CHECK (pct IS NULL OR pct > 0),
    window_days    INTEGER CHECK (window_days IS NULL OR window_days > 0),
    enabled        INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    CHECK ((target_kind = 'ticker' AND ticker IS NOT NULL AND watchlist_id IS NULL)
        OR (target_kind = 'watchlist' AND watchlist_id IS NOT NULL AND ticker IS NULL)),
    CHECK ((condition IN ('crosses_above', 'crosses_below') AND level IS NOT NULL)
        OR (condition = 'moves_pct' AND pct IS NOT NULL AND window_days IS NOT NULL))
);
CREATE TABLE price_alert_state (
    rule_id          TEXT NOT NULL REFERENCES price_alert_rules(id) ON DELETE CASCADE,
    ticker           TEXT NOT NULL,
    last_price       REAL NOT NULL,
    last_observed_at TEXT NOT NULL,                 -- ISO date or timestamp
    PRIMARY KEY (rule_id, ticker)
);
CREATE TABLE price_alert_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id         TEXT NOT NULL REFERENCES price_alert_rules(id) ON DELETE CASCADE,
    owner_id        TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    observed_at     TEXT NOT NULL,
    price           REAL NOT NULL,
    detail          TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (rule_id, ticker, observed_at)
);
CREATE TABLE telegram_links (
    chat_id    TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    username   TEXT,
    linked_at  TEXT NOT NULL
);
CREATE TABLE telegram_link_codes (
    code_hash  TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT
);
CREATE TABLE telegram_bot_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE assistant_conversations (
    id         TEXT PRIMARY KEY,                    -- cnv_<hex>
    owner_id   TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL DEFAULT '',
    -- 1: no write tool is offered in this conversation.
    research_only INTEGER NOT NULL DEFAULT 0 CHECK (research_only IN (0, 1)),
    -- Tool categories the assistant turned on beyond the default set.
    tool_categories_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE assistant_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content         TEXT NOT NULL DEFAULT '',
    tool_calls_json TEXT,                           -- the model's tool calls (assistant rows)
    tool_call_id    TEXT,                           -- the call a tool row answers
    tool_name       TEXT,
    created_at      TEXT NOT NULL
);
CREATE TABLE assistant_pending_actions (
    id              TEXT PRIMARY KEY,               -- act_<hex>
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    tool_call_id    TEXT NOT NULL,
    tool_name       TEXT NOT NULL,
    arguments_json  TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'approved', 'rejected', 'done', 'failed')),
    result_json     TEXT,
    created_at      TEXT NOT NULL,
    decided_at      TEXT
);
CREATE TABLE portfolio_tax_settings (
    portfolio_id TEXT PRIMARY KEY REFERENCES portfolios(id) ON DELETE CASCADE,
    jurisdiction TEXT NOT NULL DEFAULT 'us' CHECK (jurisdiction IN ('us', 'eu', 'uk')),
    lot_method   TEXT NOT NULL DEFAULT 'fifo' CHECK (lot_method IN ('fifo', 'specific')),
    wash_sales   INTEGER NOT NULL DEFAULT 1 CHECK (wash_sales IN (0, 1)),
    updated_at   TEXT NOT NULL,
    updated_by   TEXT NOT NULL
);
CREATE TABLE tax_lot_picks (
    portfolio_id TEXT NOT NULL,
    sell_fill_id INTEGER NOT NULL REFERENCES fills(id) ON DELETE CASCADE,
    buy_fill_id  INTEGER NOT NULL REFERENCES fills(id) ON DELETE CASCADE,
    quantity     REAL NOT NULL CHECK (quantity > 0),
    created_at   TEXT NOT NULL,
    created_by   TEXT NOT NULL,
    PRIMARY KEY (sell_fill_id, buy_fill_id)
);
CREATE TABLE order_drafts (
    id              TEXT PRIMARY KEY,               -- od_<hex>
    owner_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    portfolio_id    TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    source          TEXT NOT NULL CHECK (source IN ('assistant', 'console', 'mcp')),
    conversation_id TEXT,
    retry_key       TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    side            TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity        REAL NOT NULL CHECK (quantity > 0),
    order_type      TEXT NOT NULL CHECK (order_type IN ('market', 'limit')),
    limit_price     REAL,
    reason          TEXT NOT NULL,
    reference_price REAL NOT NULL,
    notional        REAL NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'placed', 'rejected', 'expired', 'cancelled')),
    client_id       TEXT,                           -- the manual order it became
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    decided_at      TEXT,
    decided_by      TEXT,
    decision_note   TEXT,
    UNIQUE (owner_id, retry_key)
);
CREATE TABLE assistant_turns (
    id              TEXT PRIMARY KEY,               -- trn_<hex>
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    owner_id        TEXT NOT NULL,
    model           TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    status          TEXT NOT NULL,
    steps           INTEGER NOT NULL DEFAULT 0,
    trace_json      TEXT NOT NULL DEFAULT '[]',
    draft_ids_json  TEXT NOT NULL DEFAULT '[]',
    started_at      TEXT NOT NULL,
    finished_at     TEXT
);
CREATE TABLE assistant_freezes (
    user_id      TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    frozen_until TEXT NOT NULL,
    reason       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE TABLE portfolio_cash_flows (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    flow_date    TEXT NOT NULL,                     -- ISO date
    kind         TEXT NOT NULL CHECK (kind IN ('deposit', 'withdrawal')),
    amount       REAL NOT NULL CHECK (amount > 0),  -- always positive, kind gives the sign
    note         TEXT,
    created_at   TEXT NOT NULL,
    created_by   TEXT NOT NULL
);
CREATE TABLE live_allocations (
    portfolio_id TEXT PRIMARY KEY REFERENCES portfolios(id),
    amount       REAL NOT NULL CHECK (amount >= 0),
    currency     TEXT NOT NULL CHECK (length(currency) = 3),
    reason       TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    updated_at   TEXT NOT NULL,
    updated_by   TEXT NOT NULL CHECK (length(trim(updated_by)) > 0)
);
CREATE TABLE broker_gateway_status (
    gateway              TEXT PRIMARY KEY,
    mode                 TEXT NOT NULL CHECK (mode IN ('paper', 'live')),
    connected            INTEGER NOT NULL CHECK (connected IN (0, 1)),
    last_check_at        TEXT NOT NULL,
    last_ok_at           TEXT,
    down_since           TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    -- a real fault (login refused, wrong account, competing session), or NULL
    fault                TEXT,
    detail               TEXT,
    latency_ms           REAL,
    alerted_at           TEXT,
    paused_at            TEXT
);
CREATE TABLE settlement_ledger (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL,
    fill_id      INTEGER NOT NULL UNIQUE REFERENCES fills(id),
    ticker       TEXT NOT NULL,
    side         TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    currency     TEXT NOT NULL CHECK (length(currency) = 3),
    -- signed cash: negative for a buy, positive for a sell
    amount       REAL NOT NULL,
    trade_date   TEXT NOT NULL,
    settle_date  TEXT NOT NULL CHECK (settle_date >= trade_date)
);
CREATE TABLE account_restricted (
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    ticker       TEXT NOT NULL,
    reason       TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    source       TEXT NOT NULL CHECK (source IN ('owner', 'broker')),
    created_at   TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, ticker)
);
CREATE TABLE product_documents (
    ticker        TEXT NOT NULL,
    jurisdiction  TEXT NOT NULL CHECK (jurisdiction IN ('eu', 'uk')),
    kid_available INTEGER NOT NULL CHECK (kid_available IN (0, 1)),
    source        TEXT NOT NULL CHECK (source IN ('owner', 'broker')),
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (ticker, jurisdiction)
);
CREATE TABLE broker_contracts (
    broker           TEXT NOT NULL,
    ticker           TEXT NOT NULL,
    con_id           TEXT NOT NULL,
    symbol           TEXT NOT NULL,
    sec_type         TEXT NOT NULL,
    exchange         TEXT NOT NULL,
    primary_exchange TEXT,
    currency         TEXT NOT NULL CHECK (length(currency) = 3),
    min_tick         REAL NOT NULL CHECK (min_tick > 0),
    price_magnifier  INTEGER NOT NULL DEFAULT 1 CHECK (price_magnifier >= 1),
    trading_class    TEXT,
    isin             TEXT,
    verified_at      TEXT NOT NULL,
    PRIMARY KEY (broker, ticker)
);
CREATE TABLE research_sessions (
    id               TEXT PRIMARY KEY,               -- rs_<hex>
    owner_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    goal             TEXT NOT NULL,
    universe_json    TEXT NOT NULL DEFAULT '[]',     -- tickers, fixed for the session
    universe_id      TEXT,                           -- or a stored universe
    model            TEXT NOT NULL,
    model_cutoff     TEXT NOT NULL,                  -- ISO date: the model's training cutoff
    prompt_version   TEXT NOT NULL,
    max_trials       INTEGER NOT NULL CHECK (max_trials > 0),
    max_proposals    INTEGER NOT NULL CHECK (max_proposals > 0),
    max_cpu_seconds  REAL NOT NULL CHECK (max_cpu_seconds > 0),
    trials_used      INTEGER NOT NULL DEFAULT 0,
    cpu_seconds_used REAL NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'done', 'stopped', 'failed')),
    stop_reason      TEXT,
    summary          TEXT,
    job_id           TEXT,
    created_at       TEXT NOT NULL,
    started_at       TEXT,
    finished_at      TEXT
);
CREATE TABLE research_proposals (
    id               TEXT PRIMARY KEY,               -- rp_<hex>
    session_id       TEXT NOT NULL REFERENCES research_sessions(id) ON DELETE CASCADE,
    seq              INTEGER NOT NULL,
    hypothesis       TEXT,
    premortem        TEXT,
    class_path       TEXT,
    arguments_json   TEXT NOT NULL DEFAULT '{}',     -- what the model proposed
    status           TEXT NOT NULL
                     CHECK (status IN ('rejected', 'running', 'done', 'failed', 'stopped')),
    reason           TEXT,
    validation_start TEXT,                           -- ISO date the out-of-sample window starts
    budget           INTEGER,
    lab_run_id       TEXT,
    verdict          TEXT,
    best_score       REAL,
    trials           INTEGER NOT NULL DEFAULT 0,
    cpu_seconds      REAL NOT NULL DEFAULT 0,
    outcome_json     TEXT,
    created_at       TEXT NOT NULL,
    finished_at      TEXT,
    UNIQUE (session_id, seq)
);
CREATE TABLE screens (
    id         TEXT PRIMARY KEY,                -- scr_<hex>
    owner_id   TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    spec_json  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (owner_id, name)
);
CREATE TABLE model_versions (
    strategy_id   TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    version       INTEGER NOT NULL CHECK (version >= 1),
    -- relative to the artifacts folder, like strategies.artifact_path
    artifact_path TEXT NOT NULL,
    status        TEXT NOT NULL
                  CHECK (status IN ('live', 'candidate', 'archived', 'rejected', 'failed')),
    train_start   TEXT,                       -- ISO date, NULL for the baseline
    train_end     TEXT,                       -- ISO date, NULL for the baseline
    fit_json      TEXT,                       -- JSON summary of the fit
    error         TEXT,                       -- why the fit failed (status failed)
    created_by    TEXT NOT NULL CHECK (length(trim(created_by)) > 0),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (strategy_id, version)
);
CREATE TABLE model_version_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id       TEXT NOT NULL,
    version           INTEGER NOT NULL,
    kind              TEXT NOT NULL
                      CHECK (kind IN ('baseline', 'candidate', 'swap', 'reject',
                                      'supersede', 'fail')),
    from_status       TEXT,
    to_status         TEXT NOT NULL,
    actor             TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    reason            TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    override          INTEGER NOT NULL DEFAULT 0 CHECK (override IN (0, 1)),
    check_passed      INTEGER CHECK (check_passed IN (0, 1)),   -- NULL: no report
    check_report_json TEXT,
    created_at        TEXT NOT NULL
);
CREATE TABLE model_version_snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tick_id        TEXT NOT NULL REFERENCES tick_runs(id),
    strategy_id    TEXT NOT NULL,
    version        INTEGER NOT NULL,
    as_of          TEXT NOT NULL,
    taken_at       TEXT NOT NULL,
    cash           REAL NOT NULL,
    positions_json TEXT NOT NULL,
    total_value    REAL NOT NULL,
    UNIQUE (strategy_id, version, as_of),
    FOREIGN KEY (strategy_id, version)
        REFERENCES model_versions(strategy_id, version) ON DELETE CASCADE
);
CREATE TABLE "subscriptions" (
    id                   TEXT PRIMARY KEY,
    user_id              TEXT NOT NULL REFERENCES users(id),
    strategy_id          TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    portfolio_id         TEXT REFERENCES portfolios(id),
    mode                 TEXT NOT NULL CHECK (mode IN ('notify', 'paper', 'approve', 'auto')),
    weight               REAL NOT NULL DEFAULT 1.0 CHECK (weight >= 0),
    risk_overrides_json  TEXT NOT NULL DEFAULT '{}',
    enabled              INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    paper_days_completed INTEGER NOT NULL DEFAULT 0 CHECK (paper_days_completed >= 0),
    paper_last_as_of     TEXT,
    auto_enabled_at      TEXT,
    auto_enabled_by      TEXT,
    paused_reason        TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    paper_since          TEXT,
    CHECK (mode = 'notify' OR portfolio_id IS NOT NULL)
);
CREATE TABLE event_alert_prefs (
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic      TEXT NOT NULL,
    enabled    INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, topic)
);
CREATE TABLE live_stage_changes (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id     TEXT NOT NULL REFERENCES portfolios(id),
    from_stage       TEXT NOT NULL
                     CHECK (from_stage IN ('sim_paper', 'broker_paper', 'live_small', 'live_scale')),
    to_stage         TEXT NOT NULL
                     CHECK (to_stage IN ('sim_paper', 'broker_paper', 'live_small', 'live_scale')),
    direction        TEXT NOT NULL CHECK (direction IN ('promote', 'demote')),
    actor            TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    reason           TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    -- JSON GateReport for a promotion, NULL for a demotion
    gate_report_json TEXT,
    created_at       TEXT NOT NULL,
    CHECK (from_stage <> to_stage),
    CHECK (direction = 'demote' OR gate_report_json IS NOT NULL)
);
CREATE TABLE live_gate_days (
    portfolio_id             TEXT NOT NULL REFERENCES portfolios(id),
    session_date             TEXT NOT NULL,
    stage                    TEXT NOT NULL
                             CHECK (stage IN ('sim_paper', 'broker_paper', 'live_small',
                                              'live_scale')),
    -- orders created that session: sent to the broker, filled (in part or
    -- whole), rejected by the broker, refused by our own rules, and not
    -- terminal when the metrics were taken
    orders_sent              INTEGER NOT NULL DEFAULT 0 CHECK (orders_sent >= 0),
    orders_filled            INTEGER NOT NULL DEFAULT 0 CHECK (orders_filled >= 0),
    orders_rejected          INTEGER NOT NULL DEFAULT 0 CHECK (orders_rejected >= 0),
    orders_refused           INTEGER NOT NULL DEFAULT 0 CHECK (orders_refused >= 0),
    stuck_orders             INTEGER NOT NULL DEFAULT 0 CHECK (stuck_orders >= 0),
    fills                    INTEGER NOT NULL DEFAULT 0 CHECK (fills >= 0),
    fills_missing_commission INTEGER NOT NULL DEFAULT 0 CHECK (fills_missing_commission >= 0),
    -- fill quality: realised shortfall minus the cost model's estimate
    tca_orders               INTEGER NOT NULL DEFAULT 0 CHECK (tca_orders >= 0),
    tca_gap_bps              REAL,
    -- tracking against the model book (NULL when either side has no return)
    live_return              REAL,
    model_return             REAL,
    -- unexplained reconciliation items (NULL: no reconcile report to read)
    drift_items              INTEGER CHECK (drift_items IS NULL OR drift_items >= 0),
    clean                    INTEGER NOT NULL CHECK (clean IN (0, 1)),
    computed_at              TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, session_date)
);
CREATE TABLE economic_alert_prefs (
    user_id        TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    countries_json TEXT,                  -- JSON list of country codes, or NULL
    min_importance TEXT NOT NULL DEFAULT 'high'
                   CHECK (min_importance IN ('low', 'medium', 'high')),
    updated_at     TEXT NOT NULL          -- ISO-8601 UTC
);
CREATE TABLE "account_profiles" (
    portfolio_id   TEXT PRIMARY KEY REFERENCES portfolios(id),
    account_type   TEXT NOT NULL DEFAULT 'cash' CHECK (account_type IN ('cash', 'margin')),
    client_class   TEXT NOT NULL DEFAULT 'retail'
                   CHECK (client_class IN ('retail', 'professional')),
    fx_policy      TEXT NOT NULL DEFAULT 'refuse' CHECK (fx_policy IN ('refuse', 'convert')),
    wash_sale_mode TEXT NOT NULL DEFAULT 'warn' CHECK (wash_sale_mode IN ('warn', 'block')),
    allow_short    INTEGER NOT NULL DEFAULT 0 CHECK (allow_short IN (0, 1)),
    updated_at     TEXT NOT NULL,
    updated_by     TEXT NOT NULL CHECK (length(trim(updated_by)) > 0),
    -- shorts need a margin account
    CHECK (allow_short = 0 OR account_type = 'margin')
);
CREATE TABLE engine_runs (
    id              TEXT PRIMARY KEY,
    session_date    TEXT NOT NULL,
    mode            TEXT NOT NULL CHECK (mode IN ('live', 'replay')),
    status          TEXT NOT NULL
                    CHECK (status IN ('running', 'stopped', 'failed', 'crashed')),
    pid             INTEGER,
    started_at      TEXT NOT NULL,
    heartbeat_at    TEXT,
    finished_at     TEXT,
    last_close_at   TEXT,
    bar_closes      INTEGER NOT NULL DEFAULT 0,
    orders_routed   INTEGER NOT NULL DEFAULT 0,
    recovered_from  TEXT REFERENCES engine_runs(id),
    error           TEXT,
    summary_json    TEXT
);
CREATE TABLE "risk_halts" (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL
                 CHECK (kind IN ('month_loss', 'week_loss', 'drawdown', 'operational', 'kill',
                                 'runaway', 'broker_drift', 'intraday_loss')),
    scope        TEXT NOT NULL CHECK (scope IN ('global', 'user', 'portfolio')),
    user_id      TEXT,
    portfolio_id TEXT,
    halt         TEXT NOT NULL DEFAULT 'buys' CHECK (halt IN ('buys', 'all')),
    reason       TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    tripped_by   TEXT NOT NULL CHECK (length(trim(tripped_by)) > 0),
    tripped_at   TEXT NOT NULL,
    expires_on   TEXT,
    cleared_at   TEXT,
    cleared_by   TEXT,
    clear_reason TEXT,
    CHECK (
        (scope = 'global' AND user_id IS NULL AND portfolio_id IS NULL)
        OR (scope = 'user' AND user_id IS NOT NULL AND portfolio_id IS NULL)
        OR (scope = 'portfolio' AND portfolio_id IS NOT NULL)
    ),
    CHECK (
        (cleared_at IS NULL AND cleared_by IS NULL AND clear_reason IS NULL)
        OR (cleared_at IS NOT NULL AND length(trim(cleared_by)) > 0
            AND length(trim(clear_reason)) > 0)
    )
);
CREATE TABLE reconcile_reports (
    id             TEXT PRIMARY KEY,                  -- rec_<hex>
    portfolio_id   TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('sod', 'submit', 'eod', 'adhoc')),
    as_of          TEXT NOT NULL,                     -- the session day (YYYY-MM-DD)
    taken_at       TEXT NOT NULL,
    status         TEXT NOT NULL
                   CHECK (status IN ('clean', 'warn', 'drift', 'outage', 'fault')),
    items_json     TEXT NOT NULL DEFAULT '[]',
    explained_json TEXT NOT NULL DEFAULT '[]',
    external_json  TEXT NOT NULL DEFAULT '{}',
    summary_json   TEXT NOT NULL DEFAULT '{}',
    detail         TEXT,
    halt_id        INTEGER REFERENCES risk_halts(id),
    paused_json    TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE intraday_snapshots (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id         TEXT NOT NULL,
    strategy_id          TEXT NOT NULL DEFAULT '',
    day                  TEXT NOT NULL,
    at                   TEXT NOT NULL,
    start_value          REAL NOT NULL,
    value                REAL NOT NULL,
    realised             REAL NOT NULL DEFAULT 0,
    unrealised           REAL NOT NULL DEFAULT 0,
    fees                 REAL NOT NULL DEFAULT 0,
    pnl                  REAL NOT NULL DEFAULT 0,
    day_return           REAL,
    high_water_pnl       REAL NOT NULL DEFAULT 0 CHECK (high_water_pnl >= 0),
    drawdown             REAL NOT NULL DEFAULT 0 CHECK (drawdown <= 0),
    gross_exposure       REAL NOT NULL DEFAULT 0,
    net_exposure         REAL NOT NULL DEFAULT 0,
    exposures_json       TEXT NOT NULL DEFAULT '{}',
    fills                INTEGER NOT NULL DEFAULT 0,
    unmarked             INTEGER NOT NULL DEFAULT 0,
    stale_marks          INTEGER NOT NULL DEFAULT 0,
    max_mark_age_seconds REAL,
    created_at           TEXT NOT NULL,
    UNIQUE (portfolio_id, strategy_id, at)
);
CREATE TABLE engine_status (
    engine_id        TEXT PRIMARY KEY CHECK (length(trim(engine_id)) > 0),
    -- the market calendar the dead-man checks (XNYS, 24/7, ...)
    calendar         TEXT NOT NULL,
    state            TEXT NOT NULL,
    started_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    -- NULL while the engine runs
    stopped_at       TEXT,
    -- the last bar close the driver dispatched, NULL before the first
    last_dispatch_at TEXT,
    snapshot_json    TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE margin_checks (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id       TEXT NOT NULL,
    checked_at         TEXT NOT NULL,
    source             TEXT NOT NULL CHECK (source IN ('tick', 'monitor')),
    currency           TEXT NOT NULL,
    equity             REAL NOT NULL,
    initial_margin     REAL NOT NULL,
    maintenance_margin REAL NOT NULL,
    excess_liquidity   REAL,
    available_funds    REAL,
    buying_power       REAL,
    cushion            REAL,
    level              TEXT NOT NULL CHECK (level IN ('ok', 'warn', 'reduce', 'call')),
    reported_type      TEXT CHECK (reported_type IS NULL OR reported_type IN ('cash', 'margin'))
);
CREATE TABLE option_approvals (
    portfolio_id TEXT PRIMARY KEY REFERENCES portfolios(id),
    level        TEXT NOT NULL CHECK (level IN ('none', 'covered', 'spreads', 'naked')),
    reason       TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    updated_at   TEXT NOT NULL,
    updated_by   TEXT NOT NULL CHECK (length(trim(updated_by)) > 0)
);
CREATE TABLE option_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    -- the broker's id for the event (unique per portfolio)
    event_id     TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('assignment', 'exercise', 'expiry')),
    contract_id  TEXT NOT NULL,
    underlying   TEXT NOT NULL,
    -- signed contracts the event removed (negative: a short position)
    quantity     REAL NOT NULL CHECK (quantity <> 0),
    -- signed shares delivered (0 for an expiry or a cash settlement)
    shares       REAL NOT NULL,
    strike       REAL NOT NULL CHECK (strike > 0),
    occurred_on  TEXT NOT NULL,
    source       TEXT NOT NULL,
    booked_at    TEXT NOT NULL,
    UNIQUE (portfolio_id, event_id)
);
CREATE TABLE "order_tickets" (
    id              TEXT PRIMARY KEY,                     -- tkt_<hex>
    portfolio_id    TEXT NOT NULL REFERENCES portfolios(id),
    tick_id         TEXT,
    as_of           TEXT NOT NULL,                        -- the decision day
    client_id       TEXT NOT NULL UNIQUE,                 -- the order it becomes
    strategy_id     TEXT,
    ticker          TEXT NOT NULL,
    side            TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity        REAL NOT NULL CHECK (quantity > 0),
    limit_price     REAL CHECK (limit_price IS NULL OR limit_price > 0),
    order_json      TEXT NOT NULL,                        -- the full order as decided
    preview_json    TEXT NOT NULL DEFAULT '{}',           -- reference price, notional, what-if
    reason_json     TEXT NOT NULL DEFAULT '{}',           -- signal, score, weight, rules
    hold            TEXT CHECK (hold IS NULL
                                OR hold IN ('approve_mode', 'runaway', 'hard_to_borrow',
                                            'options')),
    status          TEXT NOT NULL
                    CHECK (status IN ('awaiting_approval', 'approved', 'rejected', 'expired',
                                      'submitted', 'filled', 'unfilled', 'cancelled',
                                      'failed')),
    submit_after    TEXT NOT NULL,                        -- the submit window opens
    expires_at      TEXT NOT NULL,                        -- the submit deadline
    decided_by      TEXT,                                 -- actor
    decided_at      TEXT,
    decision_reason TEXT,
    submitted_at    TEXT,
    status_reason   TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    CHECK (status <> 'rejected' OR length(trim(COALESCE(decision_reason, ''))) > 0)
);
CREATE TABLE "shadow_decisions" (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tick_id     TEXT NOT NULL REFERENCES tick_runs(id),
    strategy_id TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    as_of       TEXT NOT NULL,                -- ISO date the decision was made for
    ticker      TEXT NOT NULL,
    side        TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity    REAL NOT NULL,                -- filled quantity, else as decided
    price       REAL,                         -- simulated fill price, else the decision's close
    status      TEXT NOT NULL CHECK (status IN ('filled', 'rejected', 'working', 'expired')),
    created_at  TEXT NOT NULL,
    filled_on   TEXT,                         -- ISO date of the open it filled at
    UNIQUE (strategy_id, as_of, ticker, side)
);
CREATE TABLE "model_version_decisions" (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tick_id     TEXT NOT NULL REFERENCES tick_runs(id),
    strategy_id TEXT NOT NULL,
    version     INTEGER NOT NULL,
    as_of       TEXT NOT NULL,
    ticker      TEXT NOT NULL,
    side        TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity    REAL NOT NULL,
    price       REAL,
    status      TEXT NOT NULL CHECK (status IN ('filled', 'rejected', 'working', 'expired')),
    created_at  TEXT NOT NULL,
    filled_on   TEXT,
    UNIQUE (strategy_id, version, as_of, ticker, side),
    FOREIGN KEY (strategy_id, version)
        REFERENCES model_versions(strategy_id, version) ON DELETE CASCADE
);
CREATE TABLE settings_overrides (
    key        TEXT PRIMARY KEY,                -- dotted path, e.g. production.risk.max_weight_per_ticker
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL CHECK (length(trim(updated_by)) > 0),
    reason     TEXT NOT NULL CHECK (length(trim(reason)) > 0)
);
CREATE TABLE model_feature_values (
    strategy_id TEXT NOT NULL,
    profile_id  TEXT NOT NULL,
    as_of       TEXT NOT NULL,   -- ISO date of the tick
    ticker      TEXT NOT NULL,
    values_json TEXT NOT NULL,   -- feature name to value, in training order
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (strategy_id, profile_id, as_of, ticker)
);
CREATE TABLE journal_playbooks (
    id          TEXT PRIMARY KEY,                  -- pbk_<hex>
    owner_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 60),
    description TEXT,
    archived    INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (owner_id, name)
);
CREATE TABLE trade_annotations (
    portfolio_id  TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    trade_id      INTEGER NOT NULL REFERENCES fills(id),   -- the opening fill
    playbook_id   TEXT REFERENCES journal_playbooks(id) ON DELETE SET NULL,
    followed_plan INTEGER CHECK (followed_plan IS NULL OR followed_plan IN (0, 1)),
    review        TEXT,
    updated_by    TEXT NOT NULL,                   -- "user:<id>" | "service:<name>"
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, trade_id)
);
CREATE TABLE trade_labels (
    portfolio_id TEXT NOT NULL,
    trade_id     INTEGER NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('tag', 'mistake')),
    label        TEXT NOT NULL CHECK (length(trim(label)) BETWEEN 1 AND 40),
    PRIMARY KEY (portfolio_id, trade_id, kind, label),
    FOREIGN KEY (portfolio_id, trade_id)
        REFERENCES trade_annotations(portfolio_id, trade_id) ON DELETE CASCADE
);
CREATE TABLE "alerts" (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    level        TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    title        TEXT NOT NULL,
    message      TEXT NOT NULL,
    context_json TEXT NOT NULL DEFAULT '{}',   -- JSON object: Notification.fields
    created_at   TEXT NOT NULL,                -- ISO-8601 UTC
    user_id      TEXT REFERENCES users(id),    -- NULL = audience "admins"
    category     TEXT CHECK (category IS NULL OR category IN
                    ('signal', 'order', 'risk', 'system', 'price_alert', 'event_alert',
                     'screen_alert')),
    dedupe_key   TEXT,
    read_at      TEXT
);
CREATE TABLE notification_outbox (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category      TEXT NOT NULL CHECK (category IN
                     ('signal', 'order', 'risk', 'system', 'price_alert', 'event_alert',
                     'screen_alert')),
    level         TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    urgency       TEXT NOT NULL CHECK (urgency IN ('low', 'normal', 'high')),
    title         TEXT NOT NULL,
    body          TEXT NOT NULL,
    deep_link     TEXT,                              -- app-relative path, e.g. /signals
    strategy_id   TEXT,
    portfolio_id  TEXT,
    dedupe_key    TEXT,                              -- NULL = never deduplicated
    -- 1 while the key blocks repeats; the router sets 0 once the dedupe
    -- window has passed, so the same key can fire again.
    dedupe_active INTEGER NOT NULL DEFAULT 1 CHECK (dedupe_active IN (0, 1)),
    alert_id      INTEGER REFERENCES alerts(id),      -- the in-app feed row
    created_at    TEXT NOT NULL                      -- ISO-8601 UTC
);
CREATE TABLE notification_deliveries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    notification_id INTEGER NOT NULL REFERENCES notification_outbox(id) ON DELETE CASCADE,
    user_id         TEXT NOT NULL,
    channel         TEXT NOT NULL,
    target_id       TEXT NOT NULL DEFAULT '',        -- push_subscriptions.id, or '' for one-target channels
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'deferred', 'sending', 'sent', 'failed',
                                      'dead', 'skipped')),
    attempts        INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    deferred        INTEGER NOT NULL DEFAULT 0 CHECK (deferred IN (0, 1)),  -- held by quiet hours
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT,                            -- redacted
    sent_at         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL, claimed_by TEXT,
    UNIQUE (notification_id, channel, target_id)
);
CREATE TABLE "notification_prefs" (
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category    TEXT NOT NULL CHECK (category IN
                   ('signal', 'order', 'risk', 'system', 'price_alert', 'event_alert',
                     'screen_alert')),
    strategy_id TEXT,
    channel     TEXT NOT NULL,
    enabled     INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    updated_at  TEXT NOT NULL
);
CREATE TABLE screen_alerts (
    screen_id   TEXT PRIMARY KEY REFERENCES screens(id) ON DELETE CASCADE,
    owner_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    enabled     INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    cadence     TEXT NOT NULL DEFAULT 'daily' CHECK (cadence IN ('daily', 'weekly')),
    weekday     INTEGER CHECK (weekday IS NULL OR weekday BETWEEN 0 AND 6),
    last_as_of  TEXT,                                -- the last day it ran on
    last_error  TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    CHECK (cadence = 'daily' OR weekday IS NOT NULL)
);
CREATE TABLE screen_alert_matches (
    screen_id  TEXT NOT NULL REFERENCES screen_alerts(screen_id) ON DELETE CASCADE,
    ticker     TEXT NOT NULL,
    since      TEXT NOT NULL,                        -- the day it first matched
    PRIMARY KEY (screen_id, ticker)
);
CREATE TABLE screen_alert_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id     TEXT NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    owner_id      TEXT NOT NULL,
    as_of         TEXT NOT NULL,
    tickers_json  TEXT NOT NULL,
    matched       INTEGER NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE (screen_id, as_of)
);
CREATE TABLE demo_portfolios (
    user_id    TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    seed       INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE statement_imports (
    id             TEXT PRIMARY KEY,                 -- imp_<hex>
    user_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    portfolio_id   TEXT NOT NULL REFERENCES portfolios(id),
    connection_id  TEXT NOT NULL REFERENCES broker_connections(id) ON DELETE CASCADE,
    filename       TEXT,
    mapping_json   TEXT NOT NULL,
    rows_total     INTEGER NOT NULL,
    rows_added     INTEGER NOT NULL,
    rows_duplicate INTEGER NOT NULL,
    rows_skipped   INTEGER NOT NULL,
    first_date     TEXT,
    last_date      TEXT,
    created_at     TEXT NOT NULL,
    undone_at      TEXT
, preset TEXT, kind TEXT NOT NULL DEFAULT 'activities'
    CHECK (kind IN ('activities', 'holdings')), as_of TEXT);
CREATE TABLE price_checks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of            TEXT NOT NULL,
    checked_at       TEXT NOT NULL,
    source           TEXT NOT NULL,
    status           TEXT NOT NULL
                     CHECK (status IN ('clean', 'gaps', 'systematic', 'unavailable')),
    tickers_checked  INTEGER NOT NULL DEFAULT 0,
    tickers_compared INTEGER NOT NULL DEFAULT 0,
    held_json        TEXT NOT NULL DEFAULT '[]',
    items_json       TEXT NOT NULL DEFAULT '[]',
    detail           TEXT,
    halt_id          INTEGER REFERENCES risk_halts(id)
);
CREATE TABLE trade_decisions (
    tick_id      TEXT NOT NULL,
    portfolio_id TEXT NOT NULL,
    as_of        TEXT NOT NULL,
    ticker       TEXT NOT NULL,
    step         TEXT NOT NULL,
    outcome      TEXT NOT NULL CHECK (outcome IN ('traded', 'trimmed', 'kept_out', 'held')),
    strategy_id  TEXT,
    strategies   TEXT NOT NULL DEFAULT '',
    score        REAL,
    detail_json  TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (tick_id, portfolio_id, ticker)
);
CREATE TABLE briefing_prefs (
    user_id     TEXT PRIMARY KEY REFERENCES users(id),
    pre_open    INTEGER NOT NULL DEFAULT 0 CHECK (pre_open IN (0, 1)),
    post_close  INTEGER NOT NULL DEFAULT 0 CHECK (post_close IN (0, 1)),
    updated_at  TEXT NOT NULL
);
CREATE TABLE execution_algo_settings (
    portfolio_id TEXT NOT NULL,
    strategy_id  TEXT NOT NULL DEFAULT '',
    algo         TEXT NOT NULL,
    params_json  TEXT NOT NULL DEFAULT '{}',
    updated_by   TEXT,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, strategy_id)
);
CREATE TABLE algo_parents (
    client_id    TEXT PRIMARY KEY,
    portfolio_id TEXT NOT NULL,
    ticket_id    TEXT,
    ticker       TEXT NOT NULL,
    side         TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity     REAL NOT NULL CHECK (quantity > 0),
    algo         TEXT NOT NULL,
    order_json   TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end   TEXT NOT NULL,
    state        TEXT NOT NULL DEFAULT 'accepted',
    state_reason TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE TABLE algo_slices (
    parent_client_id TEXT NOT NULL REFERENCES algo_parents(client_id),
    seq              INTEGER NOT NULL,
    child_client_id  TEXT NOT NULL UNIQUE,
    quantity         REAL NOT NULL CHECK (quantity > 0),
    send_after       TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'planned'
                     CHECK (status IN ('planned', 'sent', 'skipped')),
    status_reason    TEXT,
    sent_at          TEXT,
    PRIMARY KEY (parent_client_id, seq)
);
CREATE TABLE model_forecasts (
    strategy_id  TEXT NOT NULL REFERENCES strategies(id) ON DELETE CASCADE,
    version      INTEGER NOT NULL,
    ticker       TEXT NOT NULL,
    event_key    TEXT NOT NULL,              -- the event the forecast is about, e.g. an entry time
    as_of        TEXT NOT NULL,              -- ISO date of the first forecast of the event
    probability  REAL NOT NULL CHECK (probability >= 0 AND probability <= 1),
    outcome      INTEGER CHECK (outcome IN (0, 1)),   -- NULL until resolved
    resolved_on  TEXT,                       -- ISO date the outcome was known
    recorded_at  TEXT NOT NULL,
    PRIMARY KEY (strategy_id, version, ticker, event_key)
);
CREATE TABLE statement_import_holdings (
    import_id    TEXT NOT NULL REFERENCES statement_imports(id) ON DELETE CASCADE,
    row_id       TEXT NOT NULL,                 -- stable per line: duplicate protection
    raw_symbol   TEXT NOT NULL,                 -- ISIN, broker symbol, or CASH:<ccy>
    ticker       TEXT,                          -- NULL = not covered, or a cash line
    quantity     REAL NOT NULL,
    price        REAL,
    market_value REAL,                          -- in the line's currency
    currency     TEXT,
    description  TEXT,
    is_cash      INTEGER NOT NULL DEFAULT 0 CHECK (is_cash IN (0, 1)),
    PRIMARY KEY (import_id, row_id)
);
CREATE TABLE kill_switch_drills (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at        TEXT NOT NULL,             -- ISO time the drill finished (UTC)
    ran_by        TEXT NOT NULL,             -- who ran it, e.g. cli:<os user>
    portfolio_id  TEXT,                      -- NULL: a global drill, counts for all
    broker        TEXT NOT NULL,             -- the drill broker, never a real one
    passed        INTEGER NOT NULL CHECK (passed IN (0, 1)),
    report_json   TEXT NOT NULL              -- DrillReport.to_dict()
);
CREATE TABLE backfill_units (
    phase TEXT NOT NULL,
    unit_key TEXT NOT NULL,
    exchange TEXT,
    priority INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'retry', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0,
    rows INTEGER NOT NULL DEFAULT 0,
    cursor TEXT,
    last_error TEXT,
    next_attempt_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, in_flight_at TEXT, crashes INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (phase, unit_key)
);
CREATE TABLE backfill_phases (
    phase TEXT PRIMARY KEY,
    listed_at TEXT NOT NULL,
    units INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE backfill_calls (
    day TEXT PRIMARY KEY,
    calls INTEGER NOT NULL DEFAULT 0,
    vendor_used INTEGER,
    vendor_limit INTEGER,
    vendor_read_at TEXT
);
INSERT INTO "schema_migrations" VALUES (1, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (2, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (3, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (4, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (5, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (6, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (7, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (8, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (9, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (10, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (11, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (12, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (13, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (14, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (15, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (16, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (17, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (18, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (19, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (20, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (21, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (22, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (23, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (24, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (25, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (26, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (27, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (28, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (29, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (30, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (31, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (32, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (33, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (34, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (35, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (36, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (37, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (38, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (39, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (40, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (41, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (42, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (43, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (44, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (45, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (46, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (47, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (48, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (49, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (50, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (51, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (52, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (53, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (54, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (55, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (56, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (57, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (58, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (59, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (60, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (61, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (62, '2026-12-13T14:14:46+00:00');
INSERT INTO "schema_migrations" VALUES (63, '2026-12-13T14:14:46+00:00');
INSERT INTO "strategies" VALUES ('bah_aaa', 'stonks.strategies.examples.buy_and_hold:BuyAndHold', '{"allocation": 0.2, "ticker": "AAA.US"}', 'bah_aaa', 'active', '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00');
INSERT INTO "strategies" VALUES ('bah_bbb', 'stonks.strategies.examples.buy_and_hold:BuyAndHold', '{"allocation": 0.2, "ticker": "BBB.US"}', 'bah_bbb', 'active', '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00');
INSERT INTO "strategies" VALUES ('bah_ccc', 'stonks.strategies.examples.buy_and_hold:BuyAndHold', '{"allocation": 0.2, "ticker": "CCC.US"}', 'bah_ccc', 'active', '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00');
INSERT INTO "strategies" VALUES ('bah_btc-usd', 'stonks.strategies.examples.buy_and_hold:BuyAndHold', '{"allocation": 0.2, "ticker": "BTC-USD.CC"}', 'bah_btc-usd', 'active', '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00');
INSERT INTO "strategies" VALUES ('bah_shadow_desktop', 'stonks.strategies.examples.buy_and_hold:BuyAndHold', '{"allocation": 0.5, "ticker": "CCC.US"}', 'bah_shadow_desktop', 'shadow', '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00');
INSERT INTO "strategies" VALUES ('bah_shadow_phone', 'stonks.strategies.examples.buy_and_hold:BuyAndHold', '{"allocation": 0.5, "ticker": "CCC.US"}', 'bah_shadow_phone', 'shadow', '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00');
INSERT INTO "survival_reports" VALUES (1, 'bah_aaa', 'oos', 1, '{"sharpe_oos": 1.2}', '', '2026-12-13T14:14:46+00:00');
INSERT INTO "survival_reports" VALUES (2, 'bah_bbb', 'oos', 1, '{"sharpe_oos": 1.2}', '', '2026-12-13T14:14:46+00:00');
INSERT INTO "survival_reports" VALUES (3, 'bah_ccc', 'oos', 1, '{"sharpe_oos": 1.2}', '', '2026-12-13T14:14:46+00:00');
INSERT INTO "survival_reports" VALUES (4, 'bah_btc-usd', 'oos', 1, '{"sharpe_oos": 1.2}', '', '2026-12-13T14:14:46+00:00');
INSERT INTO "survival_reports" VALUES (5, 'bah_shadow_desktop', 'oos', 1, '{"sharpe_oos": 1.2}', '', '2026-12-13T14:14:46+00:00');
INSERT INTO "survival_reports" VALUES (6, 'bah_shadow_phone', 'oos', 1, '{"sharpe_oos": 1.2}', '', '2026-12-13T14:14:46+00:00');
INSERT INTO "tick_runs" VALUES ('tick-e2e-seed-pf_4c18e55f6602', '2026-11-09T21:00:00+00:00', '2026-11-09T21:01:00+00:00', 'ok', NULL);
INSERT INTO "tick_runs" VALUES ('tick-e2e-seed-pf_default', '2026-11-09T21:00:00+00:00', '2026-11-09T21:01:00+00:00', 'ok', NULL);
INSERT INTO "orders" VALUES ('client_id-1', 'tick-e2e-seed-pf_4c18e55f6602', 'bah_aaa', 'AAA.US', 'buy', 1.0, 'market', 1.0, 'pending', 'broker_order_id-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'status_reason-1', 'pf_default', 1.0, '2026-12-04T21:00:00+00:00', '{}', 1.0, 1.0, 1.0, 'open', 'strategy', 'manual_reason-1', 'placed_by-1', 'replaces_client_id-1', 'broker_ref-1', 1.0, 'day', 0, 'pending', 'oca_group-1', 0, 'exec_algo-1', 'parent_client_id-1');
INSERT INTO "orders" VALUES ('client_id-2', 'tick-e2e-seed-pf_default', 'bah_bbb', 'AAA.US', 'sell', 2.0, 'limit', 2.0, 'filled', 'broker_order_id-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'status_reason-2', 'pf_default', 2.0, '2026-12-04T21:00:00+00:00', '{}', 2.0, 2.0, 2.0, 'close', 'manual', 'manual_reason-2', 'placed_by-2', 'replaces_client_id-2', 'broker_ref-2', 2.0, 'gtc', 1, 'submitted', 'oca_group-2', 1, 'exec_algo-2', 'parent_client_id-2');
INSERT INTO "fills" VALUES (1, 'client_id-1', 'AAA.US', 1.0, 1.0, 1.0, '2026-12-04T21:00:00+00:00', 'pf_default', 1.0, 'broker_exec_id-1', 'USD', 1.0);
INSERT INTO "fills" VALUES (2, 'client_id-2', 'AAA.US', 2.0, 2.0, 2.0, '2026-12-04T21:00:00+00:00', 'pf_default', 2.0, 'broker_exec_id-2', 'USD', 2.0);
INSERT INTO "portfolio_snapshots" VALUES (1, 'tick-e2e-seed-pf_4c18e55f6602', '2026-11-09T21:00:00+00:00', 4321.0, '{}', 4321.0, '2026-11-09', 'pf_4c18e55f6602', 'tick');
INSERT INTO "portfolio_snapshots" VALUES (2, 'tick-e2e-seed-pf_default', '2026-11-09T21:00:00+00:00', 10000.0, '{}', 10000.0, '2026-11-09', 'pf_default', 'tick');
INSERT INTO "shadow_portfolio_snapshots" VALUES (1, 'tick-e2e-seed-pf_4c18e55f6602', 'bah_aaa', '2026-12-04', '2026-12-04T21:00:00+00:00', 1.0, '{}', 1.0);
INSERT INTO "shadow_portfolio_snapshots" VALUES (2, 'tick-e2e-seed-pf_default', 'bah_bbb', '2026-12-04', '2026-12-04T21:00:00+00:00', 2.0, '{}', 2.0);
INSERT INTO "jobs" VALUES ('id-1', 'kind-1', '{}', 'queued', 1.0, 'progress_message-1', '{}', 'error-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'owner_id-1', 'executor-1', 'worker_id-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'error_detail-1');
INSERT INTO "jobs" VALUES ('id-2', 'kind-2', '{}', 'running', 2.0, 'progress_message-2', '{}', 'error-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'owner_id-2', 'executor-2', 'worker_id-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'error_detail-2');
INSERT INTO "strategy_drafts" VALUES ('id-1', 'name-1', 'rule', '{}', 'source_code-1', 'draft', 'registered_strategy_id-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'owner_id-1');
INSERT INTO "strategy_drafts" VALUES ('id-2', 'name-2', 'code', '{}', 'source_code-2', 'registered', 'registered_strategy_id-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'owner_id-2');
INSERT INTO "lab_runs" VALUES ('id-1', 'strategy_class-1', 'hypothesis-1', 'premortem-1', 'tuner-1', 'objective-1', 1, 1, '{}', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'pass', 'family-1', 'error-1', 'error_detail-1', 1, '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "lab_runs" VALUES ('id-2', 'strategy_class-2', 'hypothesis-2', 'premortem-2', 'tuner-2', 'objective-2', 2, 2, '{}', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'fail', 'family-2', 'error-2', 'error_detail-2', 2, '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "lab_trials" VALUES ('id-1', 1, '{}', 1.0, 1, 'ok', 1);
INSERT INTO "lab_trials" VALUES ('id-2', 2, '{}', 2.0, 2, 'failed', 2);
INSERT INTO "status_changes" VALUES (1, 'bah_aaa', 'status', 'shadow', 'active', 'test:e2e', 'seeded for the e2e stack', 1, NULL, NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "status_changes" VALUES (2, 'bah_bbb', 'status', 'shadow', 'active', 'test:e2e', 'seeded for the e2e stack', 1, NULL, NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "status_changes" VALUES (3, 'bah_ccc', 'status', 'shadow', 'active', 'test:e2e', 'seeded for the e2e stack', 1, NULL, NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "status_changes" VALUES (4, 'bah_btc-usd', 'status', 'shadow', 'active', 'test:e2e', 'seeded for the e2e stack', 1, NULL, NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "users" VALUES ('usr_owner', 'human', 'admin@e2e.test', 'Ada Admin', 'admin', 'active', 'replaced-in-the-fixture', 'replaced-in-the-fixture', 'UTC', '2026-12-13T14:14:46+00:00', NULL, '2026-12-13T14:14:46.369748+00:00', NULL, '2026-12-13T14:14:46.369748+00:00', '{}');
INSERT INTO "users" VALUES ('usr_0aee14057055', 'human', 'trader@e2e.test', 'Tess Trader', 'trader', 'active', 'replaced-in-the-fixture', 'replaced-in-the-fixture', 'UTC', '2026-12-13T14:14:46+00:00', NULL, '2026-12-13T14:14:46.369748+00:00', NULL, '2026-12-13T14:14:46.369748+00:00', '{}');
INSERT INTO "portfolios" VALUES ('pf_default', 'usr_owner', 'Default', 'simulated', NULL, NULL, 'USD', NULL, 0, NULL, '{}', '{}', 'active', '2026-12-13T14:14:46+00:00', NULL, 'sim_paper');
INSERT INTO "portfolios" VALUES ('pf_4c18e55f6602', 'usr_0aee14057055', 'Trader paper book', 'simulated', NULL, NULL, 'USD', 4321.0, 0, NULL, '{}', '{}', 'active', '2026-12-13T14:14:46+00:00', NULL, 'sim_paper');
INSERT INTO "audit_log" VALUES (1, 'test:e2e', 'user.create', 'user', 'usr_0aee14057055', NULL, '{"role": "trader"}', NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "audit_log" VALUES (2, 'user:usr_0aee14057055', 'portfolio.create', 'portfolio', 'pf_4c18e55f6602', 'pf_4c18e55f6602', '{"kind": "simulated", "name": "Trader paper book"}', NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "audit_log" VALUES (3, 'service:system', 'subscription.create', 'subscription', 'sub_da057ed44253', 'pf_default', '{"mode": "paper", "reason": "default_book", "strategy_id": "bah_aaa"}', NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "audit_log" VALUES (4, 'service:system', 'subscription.create', 'subscription', 'sub_adf0c41b7dc2', 'pf_default', '{"mode": "paper", "reason": "default_book", "strategy_id": "bah_bbb"}', NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "audit_log" VALUES (5, 'service:system', 'subscription.create', 'subscription', 'sub_5c4b5c180455', 'pf_default', '{"mode": "paper", "reason": "default_book", "strategy_id": "bah_ccc"}', NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "audit_log" VALUES (6, 'service:system', 'subscription.create', 'subscription', 'sub_43ac8291107a', 'pf_default', '{"mode": "paper", "reason": "default_book", "strategy_id": "bah_btc-usd"}', NULL, '2026-12-13T14:14:46+00:00');
INSERT INTO "scheduled_runs" VALUES ('id-1', 'job_name-1', 'action-1', 'run_key-1', 'scheduled_for-1', '2026-12-04', 'running', 0, 'actor-1', 'instance_id-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '{}', 'error-1');
INSERT INTO "scheduled_runs" VALUES ('id-2', 'job_name-2', 'action-2', 'run_key-2', 'scheduled_for-2', '2026-12-04', 'succeeded', 1, 'actor-2', 'instance_id-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '{}', 'error-2');
INSERT INTO "scheduler_instances" VALUES ('id-1', 'host-1', 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "scheduler_instances" VALUES ('id-2', 'host-2', 2, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "scheduler_deadline_alerts" VALUES ('job_name-1', 'run_key-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "scheduler_deadline_alerts" VALUES ('job_name-2', 'run_key-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "push_subscriptions" VALUES ('id-1', 'usr_owner', 'endpoint-1', 'p256dh-1', 'auth-1', 'user_agent-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 1, '2026-12-04T21:00:00+00:00', 'revoked_reason-1');
INSERT INTO "push_subscriptions" VALUES ('id-2', 'usr_0aee14057055', 'endpoint-2', 'p256dh-2', 'auth-2', 'user_agent-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 2, '2026-12-04T21:00:00+00:00', 'revoked_reason-2');
INSERT INTO "notification_settings" VALUES ('usr_owner', NULL, NULL, NULL, '2026-12-04T21:00:00+00:00');
INSERT INTO "notification_settings" VALUES ('usr_0aee14057055', NULL, NULL, NULL, '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_connections" VALUES ('id-1', 'usr_owner', 'provider-1', 'label-1', 'pending', 'external_user_id-1', 'pending_state_hash-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'ok', 'last_error-1', 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_connections" VALUES ('id-2', 'usr_0aee14057055', 'provider-2', 'label-2', 'active', 'external_user_id-2', 'pending_state_hash-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'partial', 'last_error-2', 2, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_credentials" VALUES ('id-1', 'key_id-1', 'ciphertext-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_credentials" VALUES ('id-2', 'key_id-2', 'ciphertext-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_accounts" VALUES ('id-1', 'external_account_id-1', 'name-1', 'institution-1', 'number_mask-1', 'USD', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_accounts" VALUES ('id-2', 'external_account_id-2', 'name-2', 'institution-2', 'number_mask-2', 'USD', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_positions" VALUES (1, 'pf_default', 'raw_symbol-1', 'AAA.US', 1.0, 1.0, 1.0, 'USD', 'description-1');
INSERT INTO "broker_positions" VALUES (2, 'pf_4c18e55f6602', 'raw_symbol-2', 'AAA.US', 2.0, 2.0, 2.0, 'USD', 'description-2');
INSERT INTO "broker_activities" VALUES (1, 'id-1', 'pf_default', 'external_account_id-1', 'provider_activity_id-1', 'trade', 'raw_symbol-1', 'AAA.US', 1.0, 1.0, 1.0, 1.0, 'USD', '2026-12-04', '2026-12-04', 'description-1', '2026-12-04T21:00:00+00:00', 'import_id-1');
INSERT INTO "broker_activities" VALUES (2, 'id-2', 'pf_4c18e55f6602', 'external_account_id-2', 'provider_activity_id-2', 'dividend', 'raw_symbol-2', 'AAA.US', 2.0, 2.0, 2.0, 2.0, 'USD', '2026-12-04', '2026-12-04', 'description-2', '2026-12-04T21:00:00+00:00', 'import_id-2');
INSERT INTO "position_attribution" VALUES (1, 'tick-e2e-seed-pf_4c18e55f6602', 'pf_default', '2026-12-04', 'AAA.US', 'bah_aaa', 'sub_da057ed44253', 1.0, 1.0, 1.0, 'target', '2026-12-04T21:00:00+00:00');
INSERT INTO "position_attribution" VALUES (2, 'tick-e2e-seed-pf_default', 'pf_4c18e55f6602', '2026-12-04', 'AAA.US', 'bah_bbb', 'sub_adf0c41b7dc2', 2.0, 2.0, 2.0, 'decision', '2026-12-04T21:00:00+00:00');
INSERT INTO "sessions" VALUES ('id_hash-1', 'usr_owner', 'csrf_hash-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'ip-1', 'user_agent-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "sessions" VALUES ('id_hash-2', 'usr_0aee14057055', 'csrf_hash-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'ip-2', 'user_agent-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "api_tokens" VALUES ('id-1', 'usr_owner', 'name-1', 'token_hash-1', 'scopes-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'toolsets-1');
INSERT INTO "api_tokens" VALUES ('id-2', 'usr_0aee14057055', 'name-2', 'token_hash-2', 'scopes-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'toolsets-2');
INSERT INTO "recovery_codes" VALUES (1, 'usr_owner', 'code_hash-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "recovery_codes" VALUES (2, 'usr_0aee14057055', 'code_hash-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "login_attempts" VALUES (1, 'email-1', 'ip-1', 'password', 0, '2026-12-04T21:00:00+00:00');
INSERT INTO "login_attempts" VALUES (2, 'email-2', 'ip-2', 'mfa', 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "journal_notes" VALUES (1, 'client_id-1', 'pf_default', 'author-1', 'note-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "corporate_action_ledger" VALUES ('pf_default', 'AAA.US', '2026-12-04', 'split', 1.0, 1.0, 1.0, 1.0, 'tick_id-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "corporate_action_ledger" VALUES ('pf_default', 'AAA.US', '2026-12-04', 'dividend', 2.0, 2.0, 2.0, 2.0, 'tick_id-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "corporate_action_ledger_start" VALUES ('pf_default', 'start_as_of-1');
INSERT INTO "risk_snapshots" VALUES (1, '2026-12-04', 'tick_id-1', 'pf_default', 'strategy_id-1', 1.0, '{}', 1.0, 1.0, 1.0, 1.0, 1.0, 1, 1.0, 1.0, 1, 1, 1, 1, 1, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1, 1, 'decay_reason-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "risk_snapshots" VALUES (2, '2026-12-04', 'tick_id-2', 'pf_default', 'strategy_id-2', 2.0, '{}', 2.0, 2.0, 2.0, 2.0, 2.0, 2, 2.0, 2.0, 2, 2, 2, 2, 2, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2, 2, 'decay_reason-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "signals" VALUES ('2026-12-04', 'strategy_id-1', 'AAA.US', 'tick_id-1', 1.0, 1, 1.0);
INSERT INTO "signals" VALUES ('2026-12-04', 'strategy_id-2', 'AAA.US', 'tick_id-2', 2.0, 2, 2.0);
INSERT INTO "signal_events" VALUES (1, '2026-12-04', 'strategy_id-1', 'AAA.US', 'entry', 'tick_id-1', 1.0, '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "signal_events" VALUES (2, '2026-12-04', 'strategy_id-2', 'AAA.US', 'exit', 'tick_id-2', 2.0, '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "portfolio_runs" VALUES (1, 'tick_id-1', 'pf_default', '2026-12-04', 'legacy', 'ok', 1, 1, 1, 0, 'buys', 'error-1', '{}', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "portfolio_runs" VALUES (2, 'tick_id-2', 'pf_default', '2026-12-04', 'paper', 'partial', 2, 2, 2, 1, 'all', 'error-2', '{}', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "financing_accruals" VALUES ('pf_default', 'accrued_through-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "financing_charges" VALUES (1, 'pf_default', 'tick_id-1', '2026-12-04', 'AAA.US', 'borrow_fee', 1.0, 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "financing_charges" VALUES (2, 'pf_default', 'tick_id-2', '2026-12-04', 'AAA.US', 'debit_interest', 2.0, 2, '2026-12-04T21:00:00+00:00');
INSERT INTO "lab_workers" VALUES ('id-1', 'host-1', 1, 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'current_job_id-1', 1, 1, 1);
INSERT INTO "lab_workers" VALUES ('id-2', 'host-2', 2, 2, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'current_job_id-2', 2, 2, 2);
INSERT INTO "onboarding_steps" VALUES ('usr_owner', 'step-1', 'done', '2026-12-04T21:00:00+00:00');
INSERT INTO "onboarding_steps" VALUES ('usr_0aee14057055', 'step-2', 'skipped', '2026-12-04T21:00:00+00:00');
INSERT INTO "onboarding_status" VALUES ('usr_owner', '2026-12-04T21:00:00+00:00');
INSERT INTO "onboarding_status" VALUES ('usr_0aee14057055', '2026-12-04T21:00:00+00:00');
INSERT INTO "watchlists" VALUES ('id-1', 'usr_owner', 'name-1', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "watchlists" VALUES ('id-2', 'usr_0aee14057055', 'name-2', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "price_alert_rules" VALUES ('id-1', 'usr_owner', NULL, 'ticker', 'AAA.US', NULL, 'crosses_above', 12.5, NULL, NULL, 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "price_alert_rules" VALUES ('id-2', 'usr_0aee14057055', NULL, 'ticker', 'AAA.US', NULL, 'crosses_below', 12.5, NULL, NULL, 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "price_alert_state" VALUES ('id-1', 'AAA.US', 1.0, '2026-12-04T21:00:00+00:00');
INSERT INTO "price_alert_state" VALUES ('id-2', 'AAA.US', 2.0, '2026-12-04T21:00:00+00:00');
INSERT INTO "price_alert_events" VALUES (1, 'id-1', 'owner_id-1', 'AAA.US', '2026-12-04T21:00:00+00:00', 1.0, 'detail-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "price_alert_events" VALUES (2, 'id-2', 'owner_id-2', 'AAA.US', '2026-12-04T21:00:00+00:00', 2.0, 'detail-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "telegram_links" VALUES ('chat_id-1', 'usr_owner', 'username-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "telegram_links" VALUES ('chat_id-2', 'usr_0aee14057055', 'username-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "telegram_link_codes" VALUES ('code_hash-1', 'usr_owner', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "telegram_link_codes" VALUES ('code_hash-2', 'usr_0aee14057055', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "telegram_bot_state" VALUES ('key-1', 'value-1');
INSERT INTO "telegram_bot_state" VALUES ('key-2', 'value-2');
INSERT INTO "assistant_conversations" VALUES ('id-1', 'usr_owner', 'title-1', 0, '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_conversations" VALUES ('id-2', 'usr_0aee14057055', 'title-2', 1, '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_messages" VALUES (1, 'id-1', 'user', 'content-1', '{}', 'tool_call_id-1', 'tool_name-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_messages" VALUES (2, 'id-2', 'assistant', 'content-2', '{}', 'tool_call_id-2', 'tool_name-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_pending_actions" VALUES ('id-1', 'id-1', 'tool_call_id-1', 'tool_name-1', '{}', 'pending', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_pending_actions" VALUES ('id-2', 'id-2', 'tool_call_id-2', 'tool_name-2', '{}', 'approved', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "portfolio_tax_settings" VALUES ('pf_default', 'us', 'fifo', 0, '2026-12-04T21:00:00+00:00', 'updated_by-1');
INSERT INTO "portfolio_tax_settings" VALUES ('pf_4c18e55f6602', 'eu', 'specific', 1, '2026-12-04T21:00:00+00:00', 'updated_by-2');
INSERT INTO "tax_lot_picks" VALUES ('pf_default', 1, 1, 1.0, '2026-12-04T21:00:00+00:00', 'created_by-1');
INSERT INTO "tax_lot_picks" VALUES ('pf_default', 2, 2, 2.0, '2026-12-04T21:00:00+00:00', 'created_by-2');
INSERT INTO "order_drafts" VALUES ('id-1', 'usr_owner', 'pf_default', 'assistant', 'conversation_id-1', 'retry_key-1', 'AAA.US', 'buy', 1.0, 'market', 1.0, 'reason-1', 1.0, 1.0, 'pending', 'client_id-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'decided_by-1', 'decision_note-1');
INSERT INTO "order_drafts" VALUES ('id-2', 'usr_0aee14057055', 'pf_4c18e55f6602', 'console', 'conversation_id-2', 'retry_key-2', 'AAA.US', 'sell', 2.0, 'limit', 2.0, 'reason-2', 2.0, 2.0, 'placed', 'client_id-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'decided_by-2', 'decision_note-2');
INSERT INTO "assistant_turns" VALUES ('id-1', 'id-1', 'owner_id-1', 'model-1', 'prompt_version-1', 'status-1', 1, '{}', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_turns" VALUES ('id-2', 'id-2', 'owner_id-2', 'model-2', 'prompt_version-2', 'status-2', 2, '{}', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_freezes" VALUES ('usr_owner', '2026-12-04T21:00:00+00:00', 'reason-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "assistant_freezes" VALUES ('usr_0aee14057055', '2026-12-04T21:00:00+00:00', 'reason-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "portfolio_cash_flows" VALUES (1, 'pf_default', '2026-12-04', 'deposit', 1.0, 'note-1', '2026-12-04T21:00:00+00:00', 'created_by-1');
INSERT INTO "portfolio_cash_flows" VALUES (2, 'pf_4c18e55f6602', '2026-12-04', 'withdrawal', 2.0, 'note-2', '2026-12-04T21:00:00+00:00', 'created_by-2');
INSERT INTO "live_allocations" VALUES ('pf_default', 1.0, 'USD', 'reason-1', '2026-12-04T21:00:00+00:00', 'updated_by-1');
INSERT INTO "live_allocations" VALUES ('pf_4c18e55f6602', 2.0, 'USD', 'reason-2', '2026-12-04T21:00:00+00:00', 'updated_by-2');
INSERT INTO "broker_gateway_status" VALUES ('gateway-1', 'paper', 0, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'down_since-1', 1, 'fault-1', 'detail-1', 1.0, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_gateway_status" VALUES ('gateway-2', 'live', 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'down_since-2', 2, 'fault-2', 'detail-2', 2.0, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "settlement_ledger" VALUES (1, 'pf_default', 1, 'AAA.US', 'buy', 'USD', 1.0, '2026-12-04', '2026-12-04');
INSERT INTO "settlement_ledger" VALUES (2, 'pf_default', 2, 'AAA.US', 'sell', 'USD', 2.0, '2026-12-04', '2026-12-04');
INSERT INTO "account_restricted" VALUES ('pf_default', 'AAA.US', 'reason-1', 'owner', '2026-12-04T21:00:00+00:00');
INSERT INTO "account_restricted" VALUES ('pf_4c18e55f6602', 'AAA.US', 'reason-2', 'broker', '2026-12-04T21:00:00+00:00');
INSERT INTO "product_documents" VALUES ('AAA.US', 'eu', 0, 'owner', '2026-12-04T21:00:00+00:00');
INSERT INTO "product_documents" VALUES ('AAA.US', 'uk', 1, 'broker', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_contracts" VALUES ('broker-1', 'AAA.US', 'con_id-1', 'symbol-1', 'sec_type-1', 'exchange-1', 'primary_exchange-1', 'USD', 1.0, 1, 'trading_class-1', 'isin-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "broker_contracts" VALUES ('broker-2', 'AAA.US', 'con_id-2', 'symbol-2', 'sec_type-2', 'exchange-2', 'primary_exchange-2', 'USD', 2.0, 2, 'trading_class-2', 'isin-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "research_sessions" VALUES ('id-1', 'usr_owner', 'goal-1', '{}', 'universe_id-1', 'model-1', 'model_cutoff-1', 'prompt_version-1', 1, 1, 1.0, 1, 1.0, 'queued', 'stop_reason-1', 'summary-1', 'job_id-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "research_sessions" VALUES ('id-2', 'usr_0aee14057055', 'goal-2', '{}', 'universe_id-2', 'model-2', 'model_cutoff-2', 'prompt_version-2', 2, 2, 2.0, 2, 2.0, 'running', 'stop_reason-2', 'summary-2', 'job_id-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "research_proposals" VALUES ('id-1', 'id-1', 1, 'hypothesis-1', 'premortem-1', 'class_path-1', '{}', 'rejected', 'reason-1', 'validation_start-1', 1, 'lab_run_id-1', 'verdict-1', 1.0, 1, 1.0, '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "research_proposals" VALUES ('id-2', 'id-2', 2, 'hypothesis-2', 'premortem-2', 'class_path-2', '{}', 'running', 'reason-2', 'validation_start-2', 2, 'lab_run_id-2', 'verdict-2', 2.0, 2, 2.0, '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "screens" VALUES ('id-1', 'usr_owner', 'name-1', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "screens" VALUES ('id-2', 'usr_0aee14057055', 'name-2', '{}', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "model_versions" VALUES ('bah_aaa', 1, 'artifact_path-1', 'live', 'train_start-1', 'train_end-1', '{}', 'error-1', 'created_by-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "model_versions" VALUES ('bah_bbb', 2, 'artifact_path-2', 'candidate', 'train_start-2', 'train_end-2', '{}', 'error-2', 'created_by-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "model_version_events" VALUES (1, 'strategy_id-1', 1, 'baseline', 'from_status-1', 'to_status-1', 'actor-1', 'reason-1', 0, 0, '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "model_version_events" VALUES (2, 'strategy_id-2', 2, 'candidate', 'from_status-2', 'to_status-2', 'actor-2', 'reason-2', 1, 1, '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "model_version_snapshots" VALUES (1, 'tick-e2e-seed-pf_4c18e55f6602', 'bah_aaa', 1, '2026-12-04', '2026-12-04T21:00:00+00:00', 1.0, '{}', 1.0);
INSERT INTO "model_version_snapshots" VALUES (2, 'tick-e2e-seed-pf_default', 'bah_bbb', 2, '2026-12-04', '2026-12-04T21:00:00+00:00', 2.0, '{}', 2.0);
INSERT INTO "subscriptions" VALUES ('sub_da057ed44253', 'usr_owner', 'bah_aaa', 'pf_default', 'paper', 1.0, '{}', 1, 0, NULL, NULL, NULL, NULL, '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00', NULL);
INSERT INTO "subscriptions" VALUES ('sub_adf0c41b7dc2', 'usr_owner', 'bah_bbb', 'pf_default', 'paper', 1.0, '{}', 1, 0, NULL, NULL, NULL, NULL, '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00', NULL);
INSERT INTO "subscriptions" VALUES ('sub_5c4b5c180455', 'usr_owner', 'bah_ccc', 'pf_default', 'paper', 1.0, '{}', 1, 0, NULL, NULL, NULL, NULL, '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00', NULL);
INSERT INTO "subscriptions" VALUES ('sub_43ac8291107a', 'usr_owner', 'bah_btc-usd', 'pf_default', 'paper', 1.0, '{}', 1, 0, NULL, NULL, NULL, NULL, '2026-12-13T14:14:46+00:00', '2026-12-13T14:14:46+00:00', NULL);
INSERT INTO "event_alert_prefs" VALUES ('usr_owner', 'topic-1', 0, '2026-12-04T21:00:00+00:00');
INSERT INTO "event_alert_prefs" VALUES ('usr_0aee14057055', 'topic-2', 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "live_stage_changes" VALUES (1, 'pf_default', 'sim_paper', 'broker_paper', 'promote', 'actor-1', 'reason-1', '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "live_stage_changes" VALUES (2, 'pf_4c18e55f6602', 'sim_paper', 'broker_paper', 'demote', 'actor-2', 'reason-2', '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "live_gate_days" VALUES ('pf_default', '2026-12-04', 'sim_paper', 1, 1, 1, 1, 1, 1, 1, 1, 1.0, 1.0, 1.0, 1, 0, '2026-12-04T21:00:00+00:00');
INSERT INTO "live_gate_days" VALUES ('pf_4c18e55f6602', '2026-12-04', 'broker_paper', 2, 2, 2, 2, 2, 2, 2, 2, 2.0, 2.0, 2.0, 2, 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "economic_alert_prefs" VALUES ('usr_owner', '{}', 'low', '2026-12-04T21:00:00+00:00');
INSERT INTO "economic_alert_prefs" VALUES ('usr_0aee14057055', '{}', 'medium', '2026-12-04T21:00:00+00:00');
INSERT INTO "account_profiles" VALUES ('pf_default', 'cash', 'retail', 'refuse', 'warn', 0, '2026-12-04T21:00:00+00:00', 'updated_by-1');
INSERT INTO "account_profiles" VALUES ('pf_4c18e55f6602', 'margin', 'professional', 'convert', 'block', 1, '2026-12-04T21:00:00+00:00', 'updated_by-2');
INSERT INTO "engine_runs" VALUES ('id-1', '2026-12-04', 'live', 'running', 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 1, 1, NULL, 'error-1', '{}');
INSERT INTO "engine_runs" VALUES ('id-2', '2026-12-04', 'replay', 'stopped', 2, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 2, 2, 'id-1', 'error-2', '{}');
INSERT INTO "risk_halts" VALUES (1, 'month_loss', 'global', NULL, NULL, 'buys', 'reason-1', 'tripped_by-1', '2026-12-04T21:00:00+00:00', NULL, NULL, NULL, NULL);
INSERT INTO "reconcile_reports" VALUES ('id-1', 'pf_default', 'sod', '2026-12-04', '2026-12-04T21:00:00+00:00', 'clean', '{}', '{}', '{}', '{}', 'detail-1', 1, '{}');
INSERT INTO "reconcile_reports" VALUES ('id-2', 'pf_default', 'submit', '2026-12-04', '2026-12-04T21:00:00+00:00', 'warn', '{}', '{}', '{}', '{}', 'detail-2', 1, '{}');
INSERT INTO "intraday_snapshots" VALUES (1, 'pf_default', '', '2026-12-04', '2026-12-04T21:00:00+00:00', 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, NULL, 0.0, 0.0, 0.0, 0.0, '{}', 0, 0, 0, NULL, '2026-12-04T21:00:00+00:00');
INSERT INTO "engine_status" VALUES ('engine_id-1', 'calendar-1', 'state-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '{}');
INSERT INTO "engine_status" VALUES ('engine_id-2', 'calendar-2', 'state-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '{}');
INSERT INTO "margin_checks" VALUES (1, 'pf_default', '2026-12-04T21:00:00+00:00', 'tick', 'USD', 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 'ok', 'cash');
INSERT INTO "margin_checks" VALUES (2, 'pf_default', '2026-12-04T21:00:00+00:00', 'monitor', 'USD', 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 'warn', 'margin');
INSERT INTO "option_approvals" VALUES ('pf_default', 'none', 'reason-1', '2026-12-04T21:00:00+00:00', 'updated_by-1');
INSERT INTO "option_approvals" VALUES ('pf_4c18e55f6602', 'covered', 'reason-2', '2026-12-04T21:00:00+00:00', 'updated_by-2');
INSERT INTO "option_events" VALUES (1, 'pf_default', 'event_id-1', 'assignment', 'contract_id-1', 'underlying-1', 1.0, 1.0, 1.0, '2026-12-04', 'source-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "option_events" VALUES (2, 'pf_4c18e55f6602', 'event_id-2', 'exercise', 'contract_id-2', 'underlying-2', 2.0, 2.0, 2.0, '2026-12-04', 'source-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "order_tickets" VALUES ('id-1', 'pf_default', 'tick_id-1', '2026-12-04', 'client_id-1', 'strategy_id-1', 'AAA.US', 'buy', 1.0, 1.0, '{}', '{}', '{}', 'approve_mode', 'awaiting_approval', 'submit_after-1', '2026-12-04T21:00:00+00:00', 'decided_by-1', '2026-12-04T21:00:00+00:00', 'decision_reason-1', '2026-12-04T21:00:00+00:00', 'status_reason-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "order_tickets" VALUES ('id-2', 'pf_4c18e55f6602', 'tick_id-2', '2026-12-04', 'client_id-2', 'strategy_id-2', 'AAA.US', 'sell', 2.0, 2.0, '{}', '{}', '{}', 'runaway', 'approved', 'submit_after-2', '2026-12-04T21:00:00+00:00', 'decided_by-2', '2026-12-04T21:00:00+00:00', 'decision_reason-2', '2026-12-04T21:00:00+00:00', 'status_reason-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "shadow_decisions" VALUES (1, 'tick-e2e-seed-pf_4c18e55f6602', 'bah_aaa', '2026-12-04', 'AAA.US', 'buy', 1.0, 1.0, 'filled', '2026-12-04T21:00:00+00:00', '2026-12-04');
INSERT INTO "shadow_decisions" VALUES (2, 'tick-e2e-seed-pf_default', 'bah_bbb', '2026-12-04', 'AAA.US', 'sell', 2.0, 2.0, 'rejected', '2026-12-04T21:00:00+00:00', '2026-12-04');
INSERT INTO "model_version_decisions" VALUES (1, 'tick-e2e-seed-pf_4c18e55f6602', 'bah_aaa', 1, '2026-12-04', 'AAA.US', 'buy', 1.0, 1.0, 'filled', '2026-12-04T21:00:00+00:00', '2026-12-04');
INSERT INTO "model_version_decisions" VALUES (2, 'tick-e2e-seed-pf_default', 'bah_bbb', 2, '2026-12-04', 'AAA.US', 'sell', 2.0, 2.0, 'rejected', '2026-12-04T21:00:00+00:00', '2026-12-04');
INSERT INTO "settings_overrides" VALUES ('key-1', '{}', '2026-12-04T21:00:00+00:00', 'updated_by-1', 'reason-1');
INSERT INTO "settings_overrides" VALUES ('key-2', '{}', '2026-12-04T21:00:00+00:00', 'updated_by-2', 'reason-2');
INSERT INTO "model_feature_values" VALUES ('strategy_id-1', 'profile_id-1', '2026-12-04', 'AAA.US', '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "model_feature_values" VALUES ('strategy_id-2', 'profile_id-2', '2026-12-04', 'AAA.US', '{}', '2026-12-04T21:00:00+00:00');
INSERT INTO "journal_playbooks" VALUES ('id-1', 'usr_owner', 'name-1', 'description-1', 0, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "journal_playbooks" VALUES ('id-2', 'usr_0aee14057055', 'name-2', 'description-2', 1, '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "trade_annotations" VALUES ('pf_default', 1, 'id-1', 0, 'review-1', 'updated_by-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "trade_labels" VALUES ('pf_default', 1, 'tag', 'label-1');
INSERT INTO "trade_labels" VALUES ('pf_default', 1, 'mistake', 'label-2');
INSERT INTO "alerts" VALUES (1, 'info', 'title-1', 'message-1', '{}', '2026-12-04T21:00:00+00:00', 'usr_owner', 'signal', 'dedupe_key-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "alerts" VALUES (2, 'warning', 'title-2', 'message-2', '{}', '2026-12-04T21:00:00+00:00', 'usr_0aee14057055', 'order', 'dedupe_key-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "notification_outbox" VALUES (1, 'usr_owner', 'signal', 'info', 'low', 'title-1', 'body-1', 'deep_link-1', 'strategy_id-1', 'pf_default', 'dedupe_key-1', 0, 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "notification_outbox" VALUES (2, 'usr_0aee14057055', 'order', 'warning', 'normal', 'title-2', 'body-2', 'deep_link-2', 'strategy_id-2', 'pf_default', 'dedupe_key-2', 1, 2, '2026-12-04T21:00:00+00:00');
INSERT INTO "notification_deliveries" VALUES (1, 1, 'user_id-1', 'channel-1', 'target_id-1', 'pending', 1, 0, '2026-12-04T21:00:00+00:00', 'last_error-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'claimed_by-1');
INSERT INTO "notification_deliveries" VALUES (2, 2, 'user_id-2', 'channel-2', 'target_id-2', 'deferred', 2, 1, '2026-12-04T21:00:00+00:00', 'last_error-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'claimed_by-2');
INSERT INTO "notification_prefs" VALUES ('usr_owner', 'signal', 'strategy_id-1', 'channel-1', 0, '2026-12-04T21:00:00+00:00');
INSERT INTO "notification_prefs" VALUES ('usr_0aee14057055', 'order', 'strategy_id-2', 'channel-2', 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "screen_alerts" VALUES ('id-1', 'usr_owner', 0, 'daily', 1, 'last_as_of-1', 'last_error-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "screen_alerts" VALUES ('id-2', 'usr_0aee14057055', 1, 'weekly', 2, 'last_as_of-2', 'last_error-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "screen_alert_matches" VALUES ('id-1', 'AAA.US', 'since-1');
INSERT INTO "screen_alert_matches" VALUES ('id-2', 'AAA.US', 'since-2');
INSERT INTO "screen_alert_events" VALUES (1, 'id-1', 'owner_id-1', '2026-12-04', '{}', 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "screen_alert_events" VALUES (2, 'id-2', 'owner_id-2', '2026-12-04', '{}', 2, '2026-12-04T21:00:00+00:00');
INSERT INTO "demo_portfolios" VALUES ('usr_owner', 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "demo_portfolios" VALUES ('usr_0aee14057055', 2, '2026-12-04T21:00:00+00:00');
INSERT INTO "statement_imports" VALUES ('id-1', 'usr_owner', 'pf_default', 'id-1', 'filename-1', '{}', 1, 1, 1, 1, '2026-12-04', '2026-12-04', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'preset-1', 'activities', '2026-12-04');
INSERT INTO "statement_imports" VALUES ('id-2', 'usr_0aee14057055', 'pf_4c18e55f6602', 'id-2', 'filename-2', '{}', 2, 2, 2, 2, '2026-12-04', '2026-12-04', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 'preset-2', 'holdings', '2026-12-04');
INSERT INTO "price_checks" VALUES (1, '2026-12-04', '2026-12-04T21:00:00+00:00', 'source-1', 'clean', 1, 1, '{}', '{}', 'detail-1', 1);
INSERT INTO "price_checks" VALUES (2, '2026-12-04', '2026-12-04T21:00:00+00:00', 'source-2', 'gaps', 2, 2, '{}', '{}', 'detail-2', 1);
INSERT INTO "trade_decisions" VALUES ('tick_id-1', 'pf_default', '2026-12-04', 'AAA.US', 'step-1', 'traded', 'strategy_id-1', 'strategies-1', 1.0, '{}');
INSERT INTO "trade_decisions" VALUES ('tick_id-2', 'pf_default', '2026-12-04', 'AAA.US', 'step-2', 'trimmed', 'strategy_id-2', 'strategies-2', 2.0, '{}');
INSERT INTO "briefing_prefs" VALUES ('usr_owner', 0, 0, '2026-12-04T21:00:00+00:00');
INSERT INTO "briefing_prefs" VALUES ('usr_0aee14057055', 1, 1, '2026-12-04T21:00:00+00:00');
INSERT INTO "execution_algo_settings" VALUES ('pf_default', 'strategy_id-1', 'algo-1', '{}', 'updated_by-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "execution_algo_settings" VALUES ('pf_default', 'strategy_id-2', 'algo-2', '{}', 'updated_by-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "algo_parents" VALUES ('client_id-1', 'pf_default', 'ticket_id-1', 'AAA.US', 'buy', 1.0, 'algo-1', '{}', 'window_start-1', 'window_end-1', 'state-1', 'state_reason-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "algo_parents" VALUES ('client_id-2', 'pf_default', 'ticket_id-2', 'AAA.US', 'sell', 2.0, 'algo-2', '{}', 'window_start-2', 'window_end-2', 'state-2', 'state_reason-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00');
INSERT INTO "algo_slices" VALUES ('client_id-1', 1, 'child_client_id-1', 1.0, 'send_after-1', 'planned', 'status_reason-1', '2026-12-04T21:00:00+00:00');
INSERT INTO "algo_slices" VALUES ('client_id-2', 2, 'child_client_id-2', 2.0, 'send_after-2', 'sent', 'status_reason-2', '2026-12-04T21:00:00+00:00');
INSERT INTO "model_forecasts" VALUES ('bah_aaa', 1, 'AAA.US', 'event_key-1', '2026-12-04', 1.0, 0, '2026-12-04', '2026-12-04T21:00:00+00:00');
INSERT INTO "statement_import_holdings" VALUES ('id-1', 'row_id-1', 'raw_symbol-1', 'AAA.US', 1.0, 1.0, 1.0, 'USD', 'description-1', 0);
INSERT INTO "statement_import_holdings" VALUES ('id-2', 'row_id-2', 'raw_symbol-2', 'AAA.US', 2.0, 2.0, 2.0, 'USD', 'description-2', 1);
INSERT INTO "kill_switch_drills" VALUES (1, '2026-12-04T21:00:00+00:00', 'ran_by-1', 'pf_default', 'broker-1', 0, '{}');
INSERT INTO "kill_switch_drills" VALUES (2, '2026-12-04T21:00:00+00:00', 'ran_by-2', 'pf_default', 'broker-2', 1, '{}');
INSERT INTO "backfill_units" VALUES ('phase-1', 'unit_key-1', 'exchange-1', 1, 'pending', 1, 1, 1, 'cursor-1', 'last_error-1', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 1);
INSERT INTO "backfill_units" VALUES ('phase-2', 'unit_key-2', 'exchange-2', 2, 'retry', 2, 2, 2, 'cursor-2', 'last_error-2', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', '2026-12-04T21:00:00+00:00', 2);
INSERT INTO "backfill_phases" VALUES ('phase-1', '2026-12-04T21:00:00+00:00', 1);
INSERT INTO "backfill_phases" VALUES ('phase-2', '2026-12-04T21:00:00+00:00', 2);
INSERT INTO "backfill_calls" VALUES ('2026-12-04', 1, 1, 1, '2026-12-04T21:00:00+00:00');
DELETE FROM sqlite_sequence;
INSERT INTO sqlite_sequence VALUES ('alerts', 2);
INSERT INTO sqlite_sequence VALUES ('assistant_messages', 2);
INSERT INTO sqlite_sequence VALUES ('audit_log', 6);
INSERT INTO sqlite_sequence VALUES ('broker_activities', 2);
INSERT INTO sqlite_sequence VALUES ('fills', 2);
INSERT INTO sqlite_sequence VALUES ('financing_charges', 2);
INSERT INTO sqlite_sequence VALUES ('intraday_snapshots', 1);
INSERT INTO sqlite_sequence VALUES ('journal_notes', 1);
INSERT INTO sqlite_sequence VALUES ('kill_switch_drills', 2);
INSERT INTO sqlite_sequence VALUES ('live_stage_changes', 2);
INSERT INTO sqlite_sequence VALUES ('login_attempts', 2);
INSERT INTO sqlite_sequence VALUES ('margin_checks', 2);
INSERT INTO sqlite_sequence VALUES ('model_version_decisions', 2);
INSERT INTO sqlite_sequence VALUES ('model_version_events', 2);
INSERT INTO sqlite_sequence VALUES ('model_version_snapshots', 2);
INSERT INTO sqlite_sequence VALUES ('notification_deliveries', 2);
INSERT INTO sqlite_sequence VALUES ('notification_outbox', 2);
INSERT INTO sqlite_sequence VALUES ('option_events', 2);
INSERT INTO sqlite_sequence VALUES ('portfolio_cash_flows', 2);
INSERT INTO sqlite_sequence VALUES ('portfolio_runs', 2);
INSERT INTO sqlite_sequence VALUES ('portfolio_snapshots', 2);
INSERT INTO sqlite_sequence VALUES ('position_attribution', 2);
INSERT INTO sqlite_sequence VALUES ('price_alert_events', 2);
INSERT INTO sqlite_sequence VALUES ('price_checks', 2);
INSERT INTO sqlite_sequence VALUES ('recovery_codes', 2);
INSERT INTO sqlite_sequence VALUES ('risk_halts', 1);
INSERT INTO sqlite_sequence VALUES ('risk_snapshots', 2);
INSERT INTO sqlite_sequence VALUES ('screen_alert_events', 2);
INSERT INTO sqlite_sequence VALUES ('settlement_ledger', 2);
INSERT INTO sqlite_sequence VALUES ('shadow_decisions', 2);
INSERT INTO sqlite_sequence VALUES ('shadow_portfolio_snapshots', 2);
INSERT INTO sqlite_sequence VALUES ('signal_events', 2);
INSERT INTO sqlite_sequence VALUES ('status_changes', 4);
INSERT INTO sqlite_sequence VALUES ('survival_reports', 6);
CREATE INDEX idx_alerts_level ON alerts(level, id);
CREATE INDEX idx_alerts_user ON alerts(user_id, id);
CREATE INDEX idx_algo_parents_state ON algo_parents(state, portfolio_id);
CREATE INDEX idx_api_tokens_user ON api_tokens(user_id, revoked_at);
CREATE INDEX idx_assistant_conversations_owner
    ON assistant_conversations(owner_id, updated_at);
CREATE INDEX idx_assistant_messages_conversation
    ON assistant_messages(conversation_id, id);
CREATE INDEX idx_assistant_turns_conversation
    ON assistant_turns(conversation_id, started_at);
CREATE INDEX idx_audit_log_actor ON audit_log(actor, id);
CREATE INDEX idx_audit_log_portfolio ON audit_log(portfolio_id, id);
CREATE INDEX idx_broker_activities_import
    ON broker_activities(import_id) WHERE import_id IS NOT NULL;
CREATE INDEX idx_broker_activities_portfolio
    ON broker_activities(portfolio_id, trade_date);
CREATE INDEX idx_broker_connections_due
    ON broker_connections(status, next_sync_at);
CREATE INDEX idx_broker_connections_user ON broker_connections(user_id);
CREATE INDEX idx_broker_credentials_key ON broker_credentials(key_id);
CREATE INDEX idx_broker_positions_portfolio ON broker_positions(portfolio_id);
CREATE INDEX idx_deliveries_due
    ON notification_deliveries(status, next_attempt_at);
CREATE INDEX idx_deliveries_user ON notification_deliveries(user_id, id);
CREATE INDEX idx_engine_runs_session ON engine_runs(session_date, started_at);
CREATE INDEX idx_engine_runs_status ON engine_runs(status);
CREATE INDEX idx_fills_order ON fills(order_client_id);
CREATE INDEX idx_fills_portfolio ON fills(portfolio_id, filled_at);
CREATE INDEX idx_financing_charges_portfolio
    ON financing_charges (portfolio_id, as_of);
CREATE INDEX idx_intraday_snapshots_day
    ON intraday_snapshots(portfolio_id, day, at);
CREATE INDEX idx_jobs_created ON jobs(created_at);
CREATE INDEX idx_jobs_executor_status ON jobs(executor, status, created_at);
CREATE INDEX idx_jobs_owner ON jobs(owner_id, created_at);
CREATE INDEX idx_jobs_status  ON jobs(status);
CREATE INDEX idx_journal_notes_order ON journal_notes(order_client_id, id);
CREATE INDEX idx_journal_notes_portfolio ON journal_notes(portfolio_id, id);
CREATE INDEX idx_lab_runs_class ON lab_runs(strategy_class, started_at);
CREATE INDEX idx_lab_runs_family ON lab_runs(family);
CREATE INDEX idx_lab_runs_open ON lab_runs(started_at) WHERE verdict IS NULL;
CREATE INDEX idx_live_stage_changes_portfolio
    ON live_stage_changes(portfolio_id, id);
CREATE INDEX idx_login_attempts_email ON login_attempts(email, created_at);
CREATE INDEX idx_login_attempts_ip ON login_attempts(ip, created_at);
CREATE INDEX idx_margin_checks_portfolio
    ON margin_checks (portfolio_id, checked_at);
CREATE INDEX idx_model_version_decisions_working
    ON model_version_decisions(strategy_id, version, status);
CREATE INDEX idx_model_version_events_strategy
    ON model_version_events(strategy_id, version, id);
CREATE INDEX idx_model_versions_status ON model_versions(status);
CREATE INDEX idx_option_events_portfolio
    ON option_events(portfolio_id, occurred_on);
CREATE INDEX idx_order_drafts_owner ON order_drafts(owner_id, status, created_at);
CREATE INDEX idx_order_tickets_due ON order_tickets(status, expires_at);
CREATE INDEX idx_order_tickets_portfolio ON order_tickets(portfolio_id, status);
CREATE INDEX idx_order_tickets_tick ON order_tickets(tick_id);
CREATE INDEX idx_orders_decided ON orders(portfolio_id, decided_at);
CREATE INDEX idx_orders_origin ON orders(portfolio_id, origin);
CREATE INDEX idx_orders_parent
    ON orders(parent_client_id) WHERE parent_client_id IS NOT NULL;
CREATE INDEX idx_orders_portfolio ON orders(portfolio_id, created_at);
CREATE INDEX idx_orders_protective
    ON orders(portfolio_id, ticker) WHERE protective = 1;
CREATE INDEX idx_orders_state ON orders(state) WHERE state IS NOT NULL;
CREATE INDEX idx_orders_strategy ON orders(strategy_id);
CREATE INDEX idx_orders_tick     ON orders(tick_id);
CREATE INDEX idx_outbox_user ON notification_outbox(user_id, id);
CREATE INDEX idx_portfolio_cash_flows ON portfolio_cash_flows(portfolio_id, flow_date);
CREATE INDEX idx_portfolio_runs_portfolio ON portfolio_runs(portfolio_id, as_of);
CREATE INDEX idx_portfolios_owner ON portfolios(owner_id);
CREATE INDEX idx_position_attribution_strategy
    ON position_attribution(strategy_id, portfolio_id, as_of);
CREATE INDEX idx_price_alert_events_owner ON price_alert_events(owner_id, id);
CREATE INDEX idx_price_alert_rules_owner ON price_alert_rules(owner_id);
CREATE INDEX idx_price_checks_as_of ON price_checks(as_of, id DESC);
CREATE INDEX idx_push_subscriptions_user ON push_subscriptions(user_id);
CREATE INDEX idx_reconcile_reports_portfolio
    ON reconcile_reports(portfolio_id, taken_at DESC);
CREATE INDEX idx_reports_strategy ON survival_reports(strategy_id);
CREATE INDEX idx_research_sessions_owner
    ON research_sessions(owner_id, created_at);
CREATE UNIQUE INDEX idx_risk_halts_open
    ON risk_halts(kind, scope, COALESCE(user_id, ''), COALESCE(portfolio_id, ''))
    WHERE cleared_at IS NULL;
CREATE INDEX idx_risk_halts_portfolio ON risk_halts(portfolio_id, id);
CREATE INDEX idx_risk_snapshots_day ON risk_snapshots(as_of);
CREATE INDEX idx_scheduled_runs_job ON scheduled_runs(job_name, scheduled_for);
CREATE INDEX idx_scheduled_runs_status ON scheduled_runs(status);
CREATE INDEX idx_screen_alert_events_owner ON screen_alert_events(owner_id, id);
CREATE INDEX idx_screen_alerts_owner ON screen_alerts(owner_id);
CREATE INDEX idx_screens_owner ON screens(owner_id, created_at);
CREATE INDEX idx_sessions_user ON sessions(user_id, revoked_at);
CREATE INDEX idx_settlement_ledger_portfolio
    ON settlement_ledger(portfolio_id, settle_date);
CREATE INDEX idx_shadow_decisions_strategy ON shadow_decisions(strategy_id, as_of);
CREATE INDEX idx_shadow_decisions_working
    ON shadow_decisions(strategy_id, status);
CREATE INDEX idx_signal_events_as_of ON signal_events(as_of, strategy_id);
CREATE INDEX idx_signals_strategy ON signals(strategy_id, as_of);
CREATE INDEX idx_signals_tick ON signals(tick_id);
CREATE INDEX idx_snapshots_as_of ON portfolio_snapshots(as_of);
CREATE INDEX idx_snapshots_portfolio ON portfolio_snapshots(portfolio_id, id);
CREATE INDEX idx_snapshots_tick ON portfolio_snapshots(tick_id);
CREATE INDEX idx_statement_imports_user ON statement_imports(user_id, created_at);
CREATE INDEX idx_status_changes_strategy ON status_changes(strategy_id, id);
CREATE INDEX idx_strategy_drafts_owner ON strategy_drafts(owner_id);
CREATE INDEX idx_strategy_drafts_updated ON strategy_drafts(updated_at);
CREATE INDEX idx_subscriptions_strategy ON subscriptions(strategy_id);
CREATE INDEX idx_subscriptions_user ON subscriptions(user_id);
CREATE INDEX idx_trade_decisions_as_of
    ON trade_decisions(portfolio_id, as_of);
CREATE INDEX idx_trade_decisions_ticker
    ON trade_decisions(portfolio_id, ticker, as_of);
CREATE INDEX idx_trade_labels_label ON trade_labels(portfolio_id, kind, label);
CREATE INDEX idx_watchlists_owner ON watchlists(owner_id, created_at);
CREATE INDEX ix_backfill_units_next ON backfill_units (phase, status, priority, unit_key);
CREATE INDEX kill_switch_drills_passed ON kill_switch_drills (passed, ran_at);
CREATE INDEX model_forecasts_open ON model_forecasts (strategy_id, version, outcome);
CREATE UNIQUE INDEX ux_broker_connections_external_user
    ON broker_connections(provider, external_user_id) WHERE external_user_id IS NOT NULL;
CREATE UNIQUE INDEX ux_broker_contracts_con_id
    ON broker_contracts(broker, con_id);
CREATE UNIQUE INDEX ux_fills_broker_exec
    ON fills(COALESCE(portfolio_id, ''), broker_exec_id) WHERE broker_exec_id IS NOT NULL;
CREATE UNIQUE INDEX ux_model_versions_live
    ON model_versions(strategy_id) WHERE status = 'live';
CREATE UNIQUE INDEX ux_notification_prefs
    ON notification_prefs(user_id, category, COALESCE(strategy_id, ''), channel);
CREATE UNIQUE INDEX ux_orders_broker_ref
    ON orders(COALESCE(portfolio_id, ''), broker_ref) WHERE broker_ref IS NOT NULL;
CREATE UNIQUE INDEX ux_outbox_user_dedupe
    ON notification_outbox(user_id, dedupe_key)
    WHERE dedupe_key IS NOT NULL AND dedupe_active = 1;
CREATE UNIQUE INDEX ux_portfolios_external_account
    ON portfolios(broker_connection_id, external_account_id)
    WHERE external_account_id IS NOT NULL;
CREATE UNIQUE INDEX ux_snapshots_sync_day
    ON portfolio_snapshots(portfolio_id, as_of) WHERE source = 'sync';
CREATE UNIQUE INDEX ux_subscriptions_portfolio_strategy
    ON subscriptions(portfolio_id, strategy_id) WHERE portfolio_id IS NOT NULL;
CREATE UNIQUE INDEX ux_subscriptions_user_strategy_notify
    ON subscriptions(user_id, strategy_id) WHERE portfolio_id IS NULL;
CREATE TRIGGER audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
CREATE TRIGGER audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
CREATE TRIGGER broker_connections_owner_immutable
BEFORE UPDATE OF user_id, provider ON broker_connections
WHEN NEW.user_id IS NOT OLD.user_id OR NEW.provider IS NOT OLD.provider
BEGIN
    SELECT RAISE(ABORT, 'broker_connections.user_id and provider are immutable');
END;
CREATE TRIGGER fills_portfolio_check
BEFORE INSERT ON fills
BEGIN
    SELECT RAISE(ABORT, 'fills.portfolio_id is required')
     WHERE NEW.portfolio_id IS NULL
       AND (SELECT portfolio_id FROM orders WHERE client_id = NEW.order_client_id) IS NULL
       AND (SELECT COUNT(*) FROM portfolios) <> 1;
    SELECT RAISE(ABORT, 'fills.portfolio_id must be its order''s portfolio')
     WHERE NEW.portfolio_id IS NOT NULL
       AND NEW.portfolio_id IS NOT
           (SELECT portfolio_id FROM orders WHERE client_id = NEW.order_client_id);
END;
CREATE TRIGGER fills_portfolio_immutable
BEFORE UPDATE OF portfolio_id ON fills
WHEN OLD.portfolio_id IS NOT NULL AND NEW.portfolio_id IS NOT OLD.portfolio_id
BEGIN
    SELECT RAISE(ABORT, 'fills.portfolio_id is immutable');
END;
CREATE TRIGGER fills_portfolio_legacy_fill
AFTER INSERT ON fills
WHEN NEW.portfolio_id IS NULL
BEGIN
    UPDATE fills
       SET portfolio_id = COALESCE(
               (SELECT portfolio_id FROM orders WHERE client_id = NEW.order_client_id),
               (SELECT id FROM portfolios))
     WHERE rowid = NEW.rowid;
END;
CREATE TRIGGER jobs_owner_legacy_fill
AFTER INSERT ON jobs
WHEN NEW.owner_id IS NULL AND (SELECT COUNT(*) FROM users WHERE kind = 'human') = 1
BEGIN
    UPDATE jobs SET owner_id = (SELECT id FROM users WHERE kind = 'human')
     WHERE rowid = NEW.rowid;
END;
CREATE TRIGGER journal_notes_portfolio_check
BEFORE INSERT ON journal_notes
WHEN NEW.portfolio_id IS NOT (SELECT portfolio_id FROM orders WHERE client_id = NEW.order_client_id)
BEGIN
    SELECT RAISE(ABORT, 'journal_notes.portfolio_id must be its order''s portfolio');
END;
CREATE TRIGGER live_stage_changes_no_delete
BEFORE DELETE ON live_stage_changes
BEGIN
    SELECT RAISE(ABORT, 'live_stage_changes is append-only');
END;
CREATE TRIGGER live_stage_changes_no_update
BEFORE UPDATE ON live_stage_changes
BEGIN
    SELECT RAISE(ABORT, 'live_stage_changes is append-only');
END;
CREATE TRIGGER model_version_events_no_delete
BEFORE DELETE ON model_version_events
BEGIN
    SELECT RAISE(ABORT, 'model_version_events is append-only');
END;
CREATE TRIGGER model_version_events_no_update
BEFORE UPDATE ON model_version_events
BEGIN
    SELECT RAISE(ABORT, 'model_version_events is append-only');
END;
CREATE TRIGGER model_versions_live_insert
BEFORE INSERT ON model_versions
WHEN NEW.status = 'live'
 AND EXISTS (SELECT 1 FROM model_versions WHERE strategy_id = NEW.strategy_id)
BEGIN
    SELECT RAISE(ABORT, 'a version becomes live through ModelVersionRegistry.swap (audited)');
END;
CREATE TRIGGER model_versions_status_audited
BEFORE UPDATE OF status ON model_versions
WHEN NEW.status IS NOT OLD.status AND NOT EXISTS (
    SELECT 1 FROM model_version_events e
    WHERE e.id = (
        SELECT MAX(id) FROM model_version_events
        WHERE strategy_id = NEW.strategy_id AND version = NEW.version
    )
      AND e.from_status = OLD.status
      AND e.to_status = NEW.status
      AND e.created_at = NEW.updated_at
)
BEGIN
    SELECT RAISE(ABORT, 'version changes go through ModelVersionRegistry (audited)');
END;
CREATE TRIGGER option_events_no_delete
BEFORE DELETE ON option_events
BEGIN
    SELECT RAISE(ABORT, 'option_events is append-only');
END;
CREATE TRIGGER option_events_no_update
BEFORE UPDATE ON option_events
BEGIN
    SELECT RAISE(ABORT, 'option_events is append-only');
END;
CREATE TRIGGER order_tickets_no_delete
BEFORE DELETE ON order_tickets
BEGIN
    SELECT RAISE(ABORT, 'order_tickets is append-only');
END;
CREATE TRIGGER orders_portfolio_check
BEFORE INSERT ON orders
BEGIN
    SELECT RAISE(ABORT, 'orders.portfolio_id is required')
     WHERE NEW.portfolio_id IS NULL AND (SELECT COUNT(*) FROM portfolios) <> 1;
    SELECT RAISE(ABORT, 'orders.portfolio_id references an unknown portfolio')
     WHERE NEW.portfolio_id IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM portfolios WHERE id = NEW.portfolio_id);
END;
CREATE TRIGGER orders_portfolio_immutable
BEFORE UPDATE OF portfolio_id ON orders
WHEN OLD.portfolio_id IS NOT NULL AND NEW.portfolio_id IS NOT OLD.portfolio_id
BEGIN
    SELECT RAISE(ABORT, 'orders.portfolio_id is immutable');
END;
CREATE TRIGGER orders_portfolio_legacy_fill
AFTER INSERT ON orders
WHEN NEW.portfolio_id IS NULL
BEGIN
    UPDATE orders SET portfolio_id = (SELECT id FROM portfolios) WHERE rowid = NEW.rowid;
END;
CREATE TRIGGER portfolios_connection_owner_insert
BEFORE INSERT ON portfolios
WHEN NEW.broker_connection_id IS NOT NULL
 AND NEW.owner_id IS NOT (SELECT user_id FROM broker_connections WHERE id = NEW.broker_connection_id)
BEGIN
    SELECT RAISE(ABORT, 'a linked portfolio must belong to the connection''s owner');
END;
CREATE TRIGGER portfolios_connection_owner_update
BEFORE UPDATE OF broker_connection_id, owner_id ON portfolios
WHEN NEW.broker_connection_id IS NOT NULL
 AND NEW.owner_id IS NOT (SELECT user_id FROM broker_connections WHERE id = NEW.broker_connection_id)
BEGIN
    SELECT RAISE(ABORT, 'a linked portfolio must belong to the connection''s owner');
END;
CREATE TRIGGER portfolios_live_stage_audited
BEFORE UPDATE OF live_stage ON portfolios
WHEN NEW.live_stage IS NOT OLD.live_stage AND NOT EXISTS (
    SELECT 1 FROM live_stage_changes c
    WHERE c.id = (SELECT MAX(id) FROM live_stage_changes WHERE portfolio_id = NEW.id)
      AND c.from_stage = OLD.live_stage
      AND c.to_stage = NEW.live_stage
)
BEGIN
    SELECT RAISE(ABORT, 'a live stage change needs a live_stage_changes row');
END;
CREATE TRIGGER portfolios_owner_immutable
BEFORE UPDATE OF owner_id ON portfolios
WHEN NEW.owner_id IS NOT OLD.owner_id
BEGIN
    SELECT RAISE(ABORT, 'portfolios.owner_id is immutable');
END;
CREATE TRIGGER risk_halts_clear_only
BEFORE UPDATE ON risk_halts
WHEN OLD.cleared_at IS NOT NULL
  OR NEW.kind IS NOT OLD.kind
  OR NEW.scope IS NOT OLD.scope
  OR NEW.user_id IS NOT OLD.user_id
  OR NEW.portfolio_id IS NOT OLD.portfolio_id
  OR NEW.halt IS NOT OLD.halt
  OR NEW.reason IS NOT OLD.reason
  OR NEW.tripped_by IS NOT OLD.tripped_by
  OR NEW.tripped_at IS NOT OLD.tripped_at
  OR NEW.expires_on IS NOT OLD.expires_on
BEGIN
    SELECT RAISE(ABORT, 'a risk halt can only be cleared, once');
END;
CREATE TRIGGER risk_halts_no_delete
BEFORE DELETE ON risk_halts
BEGIN
    SELECT RAISE(ABORT, 'risk_halts is append-only');
END;
CREATE TRIGGER snapshots_portfolio_check
BEFORE INSERT ON portfolio_snapshots
BEGIN
    SELECT RAISE(ABORT, 'portfolio_snapshots.portfolio_id is required')
     WHERE NEW.portfolio_id IS NULL AND (SELECT COUNT(*) FROM portfolios) <> 1;
    SELECT RAISE(ABORT, 'portfolio_snapshots.portfolio_id references an unknown portfolio')
     WHERE NEW.portfolio_id IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM portfolios WHERE id = NEW.portfolio_id);
END;
CREATE TRIGGER snapshots_portfolio_immutable
BEFORE UPDATE OF portfolio_id ON portfolio_snapshots
WHEN OLD.portfolio_id IS NOT NULL AND NEW.portfolio_id IS NOT OLD.portfolio_id
BEGIN
    SELECT RAISE(ABORT, 'portfolio_snapshots.portfolio_id is immutable');
END;
CREATE TRIGGER snapshots_portfolio_legacy_fill
AFTER INSERT ON portfolio_snapshots
WHEN NEW.portfolio_id IS NULL
BEGIN
    UPDATE portfolio_snapshots SET portfolio_id = (SELECT id FROM portfolios)
     WHERE rowid = NEW.rowid;
END;
CREATE TRIGGER status_changes_no_delete
BEFORE DELETE ON status_changes
BEGIN
    SELECT RAISE(ABORT, 'status_changes is append-only');
END;
CREATE TRIGGER status_changes_no_update
BEFORE UPDATE ON status_changes
BEGIN
    SELECT RAISE(ABORT, 'status_changes is append-only');
END;
CREATE TRIGGER strategies_artifact_path_audited
BEFORE UPDATE OF artifact_path ON strategies
WHEN NEW.artifact_path IS NOT OLD.artifact_path
 AND EXISTS (SELECT 1 FROM model_versions WHERE strategy_id = NEW.id)
 AND NOT EXISTS (
    SELECT 1 FROM model_versions mv
    WHERE mv.strategy_id = NEW.id AND mv.status = 'live' AND mv.artifact_path = NEW.artifact_path
)
BEGIN
    SELECT RAISE(ABORT, 'the artifact changes only through ModelVersionRegistry.swap');
END;
CREATE TRIGGER strategies_status_audited
BEFORE UPDATE OF status ON strategies
WHEN NEW.status IS NOT OLD.status AND NOT EXISTS (
    SELECT 1 FROM status_changes sc
    WHERE sc.id = (
        SELECT MAX(id) FROM status_changes WHERE strategy_id = NEW.id AND kind = 'status'
    )
      AND sc.from_status = OLD.status
      AND sc.to_status = NEW.status
      AND sc.created_at = NEW.updated_at
)
BEGIN
    SELECT RAISE(ABORT, 'status changes go through StrategyRegistry.set_status (audited)');
END;
CREATE TRIGGER strategy_drafts_owner_legacy_fill
AFTER INSERT ON strategy_drafts
WHEN NEW.owner_id IS NULL AND (SELECT COUNT(*) FROM users WHERE kind = 'human') = 1
BEGIN
    UPDATE strategy_drafts SET owner_id = (SELECT id FROM users WHERE kind = 'human')
     WHERE rowid = NEW.rowid;
END;
CREATE TRIGGER subscriptions_owner_insert
BEFORE INSERT ON subscriptions
WHEN NEW.portfolio_id IS NOT NULL
 AND NEW.user_id IS NOT (SELECT owner_id FROM portfolios WHERE id = NEW.portfolio_id)
BEGIN
    SELECT RAISE(ABORT, 'a subscription''s user must own the portfolio');
END;
CREATE TRIGGER subscriptions_owner_update
BEFORE UPDATE OF user_id, portfolio_id ON subscriptions
WHEN NEW.portfolio_id IS NOT NULL
 AND NEW.user_id IS NOT (SELECT owner_id FROM portfolios WHERE id = NEW.portfolio_id)
BEGIN
    SELECT RAISE(ABORT, 'a subscription''s user must own the portfolio');
END;
CREATE TRIGGER trade_annotations_portfolio_check
BEFORE INSERT ON trade_annotations
WHEN NEW.portfolio_id IS NOT (
    SELECT COALESCE(f.portfolio_id, o.portfolio_id)
      FROM fills f LEFT JOIN orders o ON o.client_id = f.order_client_id
     WHERE f.id = NEW.trade_id
)
BEGIN
    SELECT RAISE(ABORT, 'trade_annotations.portfolio_id must be its fill''s portfolio');
END;
COMMIT;
