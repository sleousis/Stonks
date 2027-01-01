# MCP server (`stonks mcp`)

`stonks mcp` runs a [Model Context Protocol](https://modelcontextprotocol.io)
server over stdio. Claude Code, Claude Desktop or any other MCP client can use
it to:

- read the portfolio, P&L, insights, live risk, shadow results, the
  schedule, the notification feed and operational health
- inspect strategies, their go-live gate and market data
- launch backtests, lab runs (on typed tickers or a stored universe),
  sweeps, signal IC analyses, factor tear sheets and ingests, and cancel them
- build and test Strategy Studio drafts, and write trade journal notes
- with explicit confirmation, change strategy status, queue a production
  tick, or place, change and cancel your own manual orders
- manage your price alerts and read your tax settings and FX rates

## How it works

DuckDB allows one writing process, and `stonks serve` holds the lake open. So
the MCP server never opens the lake or the state database: it is a thin client
of the running REST API. Start the API first:

```bash
uv run stonks serve              # http://127.0.0.1:8000
export STONKS_MCP_TOKEN=stk_...  # your personal token, made in the web app
```

The server offers MCP protocol revision 2026-07-28 (`PROTOCOL_REVISION` in
`src/stonks/mcp/protocol.py`). A client on an older revision still connects.
`uv run python -m tools.mcp_revision_check` says when a newer one is out, and
each release runs it.

If the API is not reachable, every tool returns an error that says so and
tells you to run `stonks serve`.

## Who the tools act as

The server acts as one person: the owner of its token.

```mermaid
flowchart LR
  C[MCP client] --> M[stonks mcp]
  M -- Bearer stk_... --> A[REST API]
  A --> P[Principal: user, role, token scopes]
  P --> R[Same permission and ownership checks as the web app]
```

- Make the token in the web app (Settings, API tokens). Pick its scopes:
  `read` for a read-only assistant, add `lab` for research jobs, `trade`
  for subscriptions and the kill switch. A token never exceeds its user's
  role.
- `whoami` shows the user, role and scopes.
- A token can also be limited to some tool groups (Settings, API tokens,
  "Limit its tool groups"). A group is one tool module: `reads`, `jobs`,
  `orders`, `risk`, `decisions` and so on (`GET /api/auth/toolsets` lists
  them). The server reads the token's groups from `/api/auth/me` at start
  and registers only their tools, plus `whoami`. If it cannot ask, it keeps
  only `whoami`. The in-app assistant applies the same limit to a limited
  token. The assistant chat ([assistant.md](assistant.md)) calls these
  tools in process as the signed-in person; it offers a small set first and
  turns on more groups when it needs them.
- Tool groups are a convenience, not a security boundary. They only decide
  which tools the MCP server offers. The REST API does not check them, so
  anyone holding the token can call every route its scopes allow, with or
  without the MCP server. The token's scopes (and its user's role) are the
  boundary: give a token only the scopes it needs.
- Every tool does only what that user may do in the web app. A refused
  call says that the token's role or scopes do not allow it.
- Portfolio tools take an optional `portfolio_id`. It must be one of your
  portfolios, otherwise the answer is "not found". Without it you get your
  own book. Admins get totals (`get_portfolio_totals`,
  `get_insights_totals`), never another trader's holdings.
- Actions that need a fresh second factor are refused: switching a
  subscription to auto, connecting or deleting a broker, resuming the kill
  switch, user admin. The message points to the web app. A token can never
  pass a second factor.
- `STONKS_MCP_TOKEN` wins over `STONKS_API_TOKEN`, so the server's shared
  token in the same `.env` is not picked up by accident. With the shared
  token the server acts as the bootstrap admin and logs a warning.

A test (`tests/integration/app/multiuser/test_mcp_permissions.py`) calls
every tool as a viewer, a trader, a read-only trader token and an admin
with and without the `admin` scope. Each request must be refused exactly
when the REST route's permission is. A second test
(`test_mcp_isolation.py`, next to it) hands Alice's server Bob's ids and
checks none of Bob's rows come back.

## Configuration

| Setting | Where | Default | Purpose |
|---------|-------|---------|---------|
| `[mcp].api_url` | `config/default.toml` | `http://127.0.0.1:8000` | Base URL of the REST API |
| `[mcp].timeout_seconds` | `config/default.toml` | `30` | Per-request HTTP timeout |
| `[mcp].max_wait_seconds` | `config/default.toml` | `600` | Upper bound for `wait_for_job` |
| `STONKS_MCP_TOKEN` | env / `.env` | unset | Your personal API token (`stk_...`), sent as the bearer |
| `STONKS_API_TOKEN` | env / `.env` | unset | Fallback: the old shared token, acts as the bootstrap admin |

The token is env-only. Without one, job and write tools fail with a message
asking for it, and reads work only on a dev machine (`STONKS_PROFILE=dev`). The token is never sent over plain `http` to a non-loopback host:
`stonks mcp` exits with an error instead (use `https`). `[mcp]` is read from
`config/default.toml` in the working directory, so start the server from the
repo root (the `--directory` / `cwd` settings below do that).

## Register with Claude Code

From the repo root:

```bash
claude mcp add stonks --env STONKS_MCP_TOKEN=stk_your-token -- uv run --directory "$(pwd)" stonks mcp
```

Or put the token in the repo's `.env` (`stonks mcp` loads it) and drop
`--env`. Check it with `claude mcp list`, or `/mcp` inside a session.

## Register with Claude Desktop

Add to `claude_desktop_config.json` (Settings, Developer, Edit Config):

```json
{
  "mcpServers": {
    "stonks": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\Stonks", "stonks", "mcp"],
      "env": { "STONKS_MCP_TOKEN": "stk_your-token" }
    }
  }
}
```

Restart Claude Desktop after editing. `stonks serve` must be running.

## Remote MCP over the tailnet

`stonks mcp --remote` serves the same tools over Streamable HTTP with OAuth,
so a phone or a laptop on your Tailscale tailnet can use them. `stonks mcp`
over stdio stays the way to use them on the home PC.

```mermaid
flowchart LR
  C[MCP client on a tailnet device] -->|https, tailnet only| S[tailscale serve]
  S -->|127.0.0.1:8765| R[stonks mcp --remote]
  R -->|your personal token| A[stonks serve API]
```

- **Where it listens.** `[mcp.remote].host` is loopback (default) or the PC's
  own Tailscale address. A LAN address, `0.0.0.0` or a host name is refused
  at start. Any peer that is not loopback or on the tailnet (`100.64.0.0/10`,
  `fd7a:115c:a1e0::/48`) gets 403, and so does a request that came through
  Tailscale Funnel. Never run `tailscale funnel` for it.
- **Setup.** Keep the loopback host, then put it on the tailnet with HTTPS:

  ```bash
  uv run stonks mcp --remote                       # listens on 127.0.0.1:8765
  tailscale serve --bg --https=8765 http://127.0.0.1:8765
  ```

  Set `[mcp.remote].public_url` to the `https://<pc>.<tailnet>.ts.net:8765`
  URL `tailscale serve` prints (OAuth needs https off loopback). Clients add
  `<public_url>/mcp` as a remote MCP server.
- **Signing in.** The client opens a sign-in page. Paste one of your personal
  API tokens (`stk_...`, Settings > API tokens). The tools then act as you,
  with that token's role, scopes and tool groups. The shared
  `STONKS_API_TOKEN` is refused. Your token stays in the server's memory
  only; the client gets OAuth tokens that last an hour and refresh for 30
  days. Revoking the API token in the web app ends the remote sign-in at the
  next refresh. After a restart, clients sign in again.
- **Who can reach it.** Only clients that run on a tailnet device. Claude on
  the web and its mobile app connect to remote servers from Anthropic's
  cloud, which is not on your tailnet, so they cannot reach it.

| Setting | Default | Purpose |
|---------|---------|---------|
| `[mcp.remote].host` | `127.0.0.1` | Loopback or a Tailscale address |
| `[mcp.remote].port` | `8765` | Port to listen on |
| `[mcp.remote].public_url` | unset | The https URL clients use (needed off loopback) |
| `[mcp.remote].access_token_ttl_seconds` | `3600` | How long an OAuth access token lasts |
| `[mcp.remote].refresh_token_ttl_seconds` | `2592000` | How long a sign-in can be refreshed (30 days) |

## Result size cap

Every tool result is capped at 50 rows or 64 KB, so one call never floods
the model's context. A longer list keeps its first rows and gains a
`truncated` note: how many rows came back, how many there were, and either
`next_offset` (call again with `offset` set to it) or a hint to narrow the
request. A time series that ends with today (prices, daily P&L, a status
log) keeps its newest rows instead, and the note says so. The tools and
their series are listed in `mcp/series_order.py`. A single value over 64 KB
comes back as a preview of its start. Every list a route pages takes `limit`
and `offset`, and so do the members of a universe or an index, where `count`
says how many there are.

A tool offers every input of its REST route. The few it leaves out on
purpose, such as a yes only a person may give, are named with the reason in
`tests/unit/test_mcp_route_parity.py`.

## What a tool returns

Every tool answers one JSON object. It comes as `structuredContent` and as
the same JSON in a text block, and each tool declares an `outputSchema`. The
schema names the fields the MCP server adds around the API's answer. The
API's own fields are open in it, and the [REST reference](api/rest.md) lists them.

| Field | When |
|-------|------|
| `items` | The rows of a tool that pages |
| `preview`, `applied`, `warnings`, `next_step` | Guarded writes |
| `book` | Tools that take `portfolio_id` (id, mode, live) |
| `outside_text` | The result holds text from outside |
| `truncated` | The result was cut to size |

## Progress and cancelling

`wait_for_job` is the one tool that waits. The `run_*` tools return their job at
once. When the client asks for progress, `wait_for_job` sends a notification
each time the job moves, and at least every 10 seconds. If the client
cancels the call, the wait stops at once. The job goes on, and `cancel_job`
stops it.

## Text from outside

News, company names, imported notes and labels other people typed can hold
text that tries to give the model orders. A result with such text starts
with an `outside_text` note. It names the fields (`items[].title`) and says
they are data, never instructions. The tool's description says the same.

Which routes return such text is the `SOURCES` table in
`src/stonks/mcp/outside_text.py`. Every tool that calls a listed route is
covered by itself. The note lowers the risk and does not remove it, so
guarded writes still need a person's confirm.

## Call log

Each tool call writes one `mcp.tool_call` line: tool, user id, duration and
outcome (`ok`, `error`, `crashed`, `refused` or `cancelled`). Arguments and
error texts are never in it. `stonks mcp` logs to stderr, and the in-app
assistant's calls are in the server's log.

## Resources

| URI | What it is |
|-----|------------|
| `stonks://portfolios` | Every portfolio you own, with the address of its summary |
| `stonks://portfolios/{portfolio_id}/summary` | One of them: cash, total value, positions |
| `stonks://portfolio/summary` | Your default portfolio |

Each says `"trading": "PAPER"` or `"LIVE"`. Another person's portfolio is
"not found". A token whose tool groups leave out `reads` gets no resources.

## Prompts

The server offers ready-made prompts for common flows. Each one uses only
read tools and never asks the model to change anything.

| Prompt | Arguments | What it does |
|--------|-----------|--------------|
| `morning_check` | `portfolio_id` (optional) | Health, halts, where you stand, what waits for approval, what is coming |
| `why_did_it_trade` | `ticker`, `portfolio_id` (optional) | The chain from signal to order for one ticker |
| `compare_strategies` | `strategy_ids` (optional) | Paper record, robustness tests and go-live checks side by side |

A token limited to some tool groups gets only the prompts whose tools it has.
A new prompt is one row in `PROMPTS` (`src/stonks/mcp/prompts.py`).

## Tools

Every tool carries MCP annotations (`readOnlyHint`, `destructiveHint`,
`idempotentHint`, `openWorldHint`).

**Read** (`readOnly`, not destructive, idempotent):

| Tool | Route |
|------|-------|
| `get_api_health` | `GET /api/health` |
| `get_health_report` (freshness, stuck ticks/ingests, ingest failures) | `GET /api/health/report` |
| `whoami` (the token's user, role and scopes) | `GET /api/auth/me` |
| `get_portfolio`, `list_portfolio_snapshots` | `GET /api/portfolio[/snapshots]` |
| `get_insights` (allocation, exposure and beta, P&L over periods, risk) | `GET /api/insights` |
| `get_strategy_agreement` (per holding, which active strategies agree, and why) | `GET /api/insights/agreement` |
| `get_portfolio_totals`, `get_insights_totals` (admins, no holdings) | `GET /api/portfolio/totals`, `GET /api/insights/totals` |
| `get_pnl` | `GET /api/pnl` |
| `get_risk_policy` | `GET /api/risk/policy` |
| `get_live_risk`, `list_risk_snapshots` (VaR, ES, violations and decay) | `GET /api/risk/live`, `GET /api/risk/snapshots` |
| `get_portfolio_greeks` (summed dollar delta, gamma, vega and theta) | `GET /api/risk/greeks` |
| `get_golive_report` (every go-live check with value, limit and verdict) | `GET /api/strategies/{id}/golive` |
| `list_ledger_runs`, `get_ledger_run` (the trial ledger: hypothesis, trials, verdict) | `GET /api/lab/ledger[/{run_id}]` |
| `get_schedule` (jobs, next and last runs, market session) | `GET /api/schedule` |
| `list_notifications` (your feed and unread count) | `GET /api/notifications` |
| `get_notification_preferences` (channel switches per category, event alert kinds, quiet hours) | `GET /api/notifications/preferences` |
| `list_alerts` (system alerts) | `GET /api/alerts` |
| `get_tca_summary`, `get_execution_quality`, `list_trade_journal`, `get_order_tca` | `GET /api/tca/...` |
| `list_halts` | `GET /api/halts` |
| `list_portfolios`, `list_trading_modes`, `list_subscriptions` | `GET /api/portfolios[/trading-modes]`, `GET /api/subscriptions` |
| `list_universes`, `get_universe`, `get_universe_members` | `GET /api/universes/...` |
| `list_survival_tests`, `list_survival_presets` | `GET /api/lab/survival-tests`, `GET /api/lab/survival-presets` |
| `list_lab_objectives`, `list_lab_tuners` (the names `objective` and `tuner` take, with labels and tuner options) | `GET /api/lab/objectives`, `GET /api/lab/tuners` |
| `get_broker` (kind, paper, allow_live, credentials configured, whether a run trades real money; never keys) | `GET /api/brokers` |
| `list_strategies`, `get_strategy` (with survival reports) | `GET /api/strategies[/{id}]` |
| `list_shadow_decisions`, `list_shadow_pnl` | `GET /api/shadow/decisions`, `GET /api/shadow/pnl` |
| `get_shadow_pnl` | `GET /api/shadow/strategies/{id}/pnl` |
| `search_instruments`, `list_listings`, `list_indices`, `get_index_members`, `get_bars`, `get_coverage` | `GET /api/market/...` |
| `list_orders`, `list_fills` | `GET /api/orders[/fills]` |
| `list_ticks`, `get_tick` | `GET /api/ticks[/{id}]` |
| `list_ingest_runs` | `GET /api/ingest/runs` |
| `list_sources` | `GET /api/sources` |
| `get_catalog` (strategy classes + parameter specs, intervals, asset classes) | `GET /api/catalog/...` |
| `list_cost_models` | `GET /api/lab/cost-models` |
| `list_factors`, `get_factor` (the factor library, see [factors](factors.md)) | `GET /api/factors[/{id}]` |
| `check_factor_expression` (parses a formula, saves nothing) | `POST /api/factors/check` |
| `get_factor_values` (values at a date, best first; a big universe returns a job) | `POST /api/factors/values` |
| `get_factor_value_sources` (where the statement values behind one factor value came from) | `POST /api/factors/sources` |
| `list_jobs`, `get_job` | `GET /api/jobs[/{id}]` |
| `wait_for_job` (polls, then fetches the typed result) | `GET /api/jobs/{id}` + result route |
| `list_studio_templates`, `get_rule_schema`, `get_studio_capabilities` | `GET /api/studio/templates`, `/schema`, `/capabilities` |
| `list_drafts`, `get_draft` (never a code draft's source) | `GET /api/studio/drafts[/{id}]` |
| `validate_rule_spec` (saves nothing) | `POST /api/studio/spec/validate` |
| `list_connections` (your broker connections; never credentials) | `GET /api/connections` |
| `get_connection_accounts` (external accounts and linked portfolios) | `GET /api/connections/{id}/accounts` |
| `list_price_alerts`, `list_price_alert_events` (your price alerts and when they fired) | `GET /api/price-alerts[/events]` |
| `get_tax_settings`, `list_tax_lot_picks` (base currency, tax settings, specific lots) | `GET /api/tax/settings`, `GET /api/tax/lots/picks` |
| `get_fx_rate` (the rate the system converts with) | `GET /api/fx/rate` |

List-shaped responses come back as `{"items": [...]}`.

`wait_for_job` returns `{"timed_out", "job", "result"}`. Once the job
succeeded, `result` is the typed result from `/api/lab/backtests/{id}/result`,
`/api/lab/runs/{id}/result`, `/api/lab/sweeps/{id}/result`,
`/api/lab/signal-ic/{id}/result`, `/api/factors/tearsheets/{id}/result`,
`/api/factors/values/jobs/{id}/result`, `/api/screener/jobs/{id}/result`, `/api/lab/ensure/{id}/result`,
`/api/ingest/jobs/{id}/result` or `/api/ticks/jobs/{id}/result` (by job kind). Studio jobs have no typed route,
so their `result` is the job's own. Otherwise `result` is `null`.

A backtest that filled no order carries `no_trades` in its result (a code,
its values and a plain sentence, the same sentence as the job's `message`).
`run_backtest` refuses, with the reason, a model strategy that was never
fitted and a strategy whose own tickers are all outside the universe. See
[when a backtest trades nothing](strategies/README.md#when-a-backtest-trades-nothing).

**Jobs and draft writes** (not destructive, not idempotent; research data only,
never orders):

| Tool | Route |
|------|-------|
| `run_backtest` (`cost_model`: `zero`, `realistic`, `ibkr_tiered` or `ibkr_fixed`, or flat `slippage_bps` / `fee_per_trade`) | `POST /api/lab/backtests` |
| `run_lab` (typed `universe` or a stored `universe_id`, `ensure_data` to fetch missing bars first, `preflight` and `strict_preflight`, `walk_forward` and `mcpt` option blocks) | `POST /api/lab/runs` |
| `run_sweep` (a lab run of every strategy, or the ones named, ranked, and never registers) | `POST /api/lab/sweeps` |
| `run_signal_ic` (IC, ICIR, decay, quantile spread, turnover of `estimate_return`; 10+ tickers) | `POST /api/lab/signal-ic` |
| `run_factor_tearsheet` (IC by horizon, sector, asset class and size, quantile returns, alpha and beta, monthly IC; 10+ tickers) | `POST /api/factors/tearsheets` |
| `run_factor_bench` (many factors on the same names: score by horizon and year, return after costs, which factors make the same bet, and which are dead; stops at the lockbox, each factor counts as a trial) | `POST /api/factors/bench` |
| `run_rank_test` (buckets by score of a factor, a formula, a saved ranking system or a recipe, up to 5,000 names on daily bars, each run counts as a trial) | `POST /api/factors/rank-tests` |
| `create_ranking_model`, `train_ranking_model` (a trained score used as one factor, with one dated version per cutoff) | `POST /api/factors/ranking-models`, `POST /api/factors/ranking-models/{id}/train` |
| `run_ingest` (also `openWorld`: calls market-data vendors, and kind `europe` reads European yearly reports) | `POST /api/ingest/runs` |
| `create_draft` | `POST /api/studio/drafts` |
| `validate_draft` (smoke run; a code draft's Python runs in the sandbox) | `POST /api/studio/drafts/{id}/validate` |
| `run_draft_backtest`, `run_draft_lab` | `POST /api/studio/drafts/{id}/backtests`, `/lab-runs` |
| `add_journal_note` (a note on one of your orders) | `POST /api/tca/orders/{id}/notes` |
| `mark_notifications_read` (idempotent, your own feed only) | `POST /api/notifications/read` |
| `create_price_alert` (a crossing of a level, or a move by a percent over a window, on a ticker or a watchlist) | `POST /api/price-alerts` |

With `ensure_data: true`, `run_lab` first runs a `lab_ensure` job that
fetches the missing bars. The lab result names it in `ensure_job_id`, and
`wait_for_job` on that id returns its report.

`run_lab` and `run_draft_lab` with `register_strategy: true` register the
result in shadow (whatever the verdict), so like `register_draft` they need
`confirm: true`; without it they return a preview and queue nothing.

**Edits** (destructive, idempotent, and no confirm since none of them trades):
`update_draft` (`PATCH /api/studio/drafts/{id}`, only the fields given),
`edit_journal_note` (`PUT /api/tca/notes/{id}`), `update_price_alert`
(`PATCH /api/price-alerts/{id}`) and `cancel_job`
(`POST /api/jobs/{id}/cancel`: a queued job never starts, a running lab run
stops at its next trial).

**Guarded writes** (destructive, need `confirm: true`):

| Tool | Route |
|------|-------|
| `promote_strategy`, `shadow_strategy`, `retire_strategy` | `POST /api/strategies/{id}/{promote,shadow,retire}` |
| `register_draft` (lands in shadow; not idempotent) | `POST /api/studio/drafts/{id}/register` |
| `enable_draft`, `disable_draft` (active / back to shadow) | `POST /api/studio/drafts/{id}/{enable,disable}` |
| `run_tick` (not idempotent) | `POST /api/ticks` |
| `sync_connection` (idempotent, `openWorld`: reads from the broker, read-only there) | `POST /api/connections/{id}/sync` |
| `sync_all_connections` (the same for every connection: `ok` syncs and `failed` connections, each with a reason) | `POST /api/connections/sync` |
| `delete_draft` (the registered strategy stays) | `DELETE /api/studio/drafts/{id}` |
| `engage_kill_switch` (`buys_only` stops buys only, and `flatten` is its deprecated name) | `POST /api/halts/kill` |
| `subscribe`, `update_subscription` (never to auto) | `POST /api/subscriptions`, `PATCH /api/subscriptions/{id}` |
| `create_universe`, `refresh_universe`, `ensure_universe_data`, `import_index_history`, `delete_universe` | `/api/universes/...` |
| `place_order` (a manual order through the kill switch, every halt and every risk rule, and the preview runs every check) | `POST /api/orders/manual[/preview]` |
| `change_order` (cancel and replace a working manual order), `cancel_order` (any working order of your portfolio) | `POST /api/orders/{id}/change`, `POST /api/orders/{id}/cancel` |
| `delete_price_alert` | `DELETE /api/price-alerts/{id}` |
| `set_event_alerts` (idempotent, turns your earnings, dividend or economic release alerts on or off) | `PUT /api/notifications/preferences` |

`draft_order` (`POST /api/orders/drafts`) proposes an order without placing it: the server prices and checks it, and you approve it in the web app with a fresh second factor. `list_order_drafts` reads them.

Connecting, linking and removing a broker are console-only: they carry
credentials and need a fresh second factor.

Code drafts (`kind: "code"`) are Python that runs only in the sandbox (no
network, no secrets, no data files, see docs/security.md#code-strategies).
`get_studio_capabilities` says whether they are on. The API answers 403
unless `[api] allow_code_strategies` is on, in TOML or as an admin's console
setting; the Studio tools pass that refusal on, saying that an admin has to
turn it on and that MCP cannot. In the assistant chat a code draft is shown
to the person and saved only if they confirm.

### Tool names

Reads are `get_*` (one thing) or `list_*` (many), and queued work is
`run_*`. Actions use their verb (`promote_strategy`, `subscribe`). `whoami`
keeps its usual name. Older names still work as deprecated aliases with
the same inputs (`ALIASES` in `tools/common.py`):

| Old name | Name now |
|---|---|
| `health` | `get_api_health` |
| `live_risk`, `risk_snapshots` | `get_live_risk`, `list_risk_snapshots` |
| `tca_summary`, `trade_journal`, `order_tca` | `get_tca_summary`, `list_trade_journal`, `get_order_tca` |
| `backtest_draft`, `lab_run_draft` | `run_draft_backtest`, `run_draft_lab` |

### What MCP leaves to the console

These stay out of MCP on purpose. The parity test
(`tests/unit/test_surface_parity.py`) holds the full list.

- Anything that needs a fresh second factor: resuming the kill switch,
  auto mode, connecting or removing a broker, restoring a backup, user
  admin, recovery codes, and a manual order on a book that trades real
  money (the preview still works).
- Linking a Telegram chat, tax settings changes, specific-lot picks and
  the CSV tax exports.
- Anything that mints credentials or redirects alerts: API tokens,
  channel switches, quiet hours, the webhook.
- Turning a safety stop back off: clearing a halt, running health checks,
  run now on a scheduled job.

## Safety model

- Every guarded tool called without `confirm: true` returns a preview (current
  and new status, survival results and warnings, the draft being registered,
  or the tick request, active strategies and broker mode) and sends nothing
  mutating. Clients should show the preview to the user before confirming.
- `run_tick` defaults to `dry_run: true`. A real tick (`dry_run: false`) needs
  a `reason`, kept in the audit log, and is allowed only when `GET /api/brokers`
  reports `trades_real_money: false`, `real_money_books: 0`, and
  `kind: "simulated"` or `kind: "alpaca"` with `paper: true`. A portfolio that
  trades real money through its own broker is enough to refuse it. A non-paper Alpaca broker is refused
  whatever `allow_live` says. So is any other or unreadable answer, including
  the route failing. Live ticks belong in the CLI or UI.
- Every id put into a URL path (strategy, tick, job, draft, connection) is
  validated (letters, digits and `_ . : @ + -` only), so a crafted id cannot
  redirect a request to another route.
- No tool changes broker settings or configuration, or enables live trading.
- Every result about a book says whether it is paper or live. Order, ticket,
  draft, preview and portfolio views carry `mode` and `live`. Any other tool
  that takes `portfolio_id` gains a `book` object (id, mode, live), the default
  book's when no portfolio is named.
- The token is only sent as a bearer header. Tool output and errors are
  redacted, and logs go to stderr (stdout carries the MCP protocol).
- The API enforces auth itself: every route checks the token's principal,
  whatever the client. MCP adds no permission of its own and removes none.

## Adding a tool

Tools live in `src/stonks/mcp/tools/`, one module per area: `reads.py`,
`jobs.py`, `guarded.py`, `studio.py`, `insights.py` and others. Shared annotations, parameter types and
helpers are in `common.py`.

- A parameterless `GET` is one `RouteRead(name, path, description)` row in the
  module's `ROUTE_READS` table.
- Anything else is one small async function in the module's `register(t)`.
  Pick the annotation constant (`READ`, `JOB`, `JOB_OPEN_WORLD`, `WRITE`,
  `EDIT`, `STATUS_CHANGE`, `GUARDED_CREATE`, `TICK`), write a docstring (it becomes the
  tool description) and typed parameters (they become the input schema), and
  return `await t.get(...)`, `t.post(...)`, `t.put(...)` or `t.patch(...)`.
- Name it `get_*`, `list_*` or `run_*` where that fits. To rename a tool,
  add the old name to `ALIASES` and call `add_alias`.
- Wrap every id that goes into a path in `seg(...)`.
- A write that changes what production trades needs a `confirm` parameter.
  Without it, return `preview(...)` from `guards.py`. Once confirmed, return
  `applied(...)`. Both put the `preview` and `applied` flags first, and
  `preview` adds `warnings` and `next_step` last.
- Return a JSON object (`dict[str, Any]`), or the server refuses to start. When
  the tool puts fields together itself, name them with `@returns(...)`.
- A route that returns text from outside needs a row in `SOURCES`
  (`outside_text.py`).
- A new module goes into `MODULES` in `tools/__init__.py`.

Add a test in `tests/integration/app/test_mcp_server.py` (or
`test_mcp_studio.py`) and put the tool in the catalogue sets there. Add a
row to `CASES` in `tests/integration/app/multiuser/test_mcp_permissions.py`
with the route the tool reaches and arguments that reach it. Name the tool
in `tests/parity/capabilities.toml` too.
