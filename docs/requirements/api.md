# Stonks interfaces (REST API, MCP, CLI, OpenAPI client, docs): requirements

Date: 2026-12-06. Branch baseline: feat/roadmap (b1e2d520). Area code: API. Read-only pass: no tests or servers were run, so "existing" rests on code and test files read, not on a test run.

Completeness critic pass (2026-12-06): added roles, states, failure modes, limits, audit, privacy, accessibility, phone, performance and cross-area rows; fixed wrong statuses (REQ-API-AUTH-10, CORE-11, CLI-6, AUTH-15 gap); removed the P49 citations (P49 does not exist, `docs/principles.md` ends at P48); split the MOB-4 duplicate of WRITE-2. Counts of operations are approximate: the draft cited 351 operations in `docs/api/rest.md` and 352 `operation_id` uses over 331 decorators; a contract test should own the number (OPS-4).

## How to read this

- Owner correction (2026-12-06): Stonks has open sign-up. Anyone who reaches the platform can register an account, and an admin can still create accounts. Rows here follow that. Rows marked "Intent review" come from the open sign-up and cross-area review of the same day. Sign-up itself is specified in [acct.md](acct.md) section 15 (REG).
- ID: `REQ-API-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (code does it today, evidence cited), partial (what is missing is said), new (not built).
- Every requirement is one testable sentence.
- Sources: code paths, docs, principle P-numbers, or external URLs. Short names for external sources:
  - `ZAL`: Zalando RESTful API Guidelines, https://opensource.zalando.com/restful-api-guidelines/
  - `AIP-n`: Google API Improvement Proposals, https://google.aip.dev/n (for example https://google.aip.dev/158)
  - `MCP`: Model Context Protocol spec, current revision 2026-07-28, https://modelcontextprotocol.io/specification/2026-07-28 (tools: https://modelcontextprotocol.io/specification/2026-07-28/server/tools, changelog: https://modelcontextprotocol.io/specification/2026-07-28/changelog)
  - `CLIG`: Command Line Interface Guidelines, https://clig.dev/
  - `RFC9457`: Problem Details, https://www.rfc-editor.org/rfc/rfc9457
  - `OWASP-API`: OWASP API Security Top 10 2023, https://owasp.org/API-Security/editions/2023/en/0x11-t10/
  - `STRIPE-IDEM`: https://docs.stripe.com/api/idempotent_requests, `STRIPE-KEYS`: https://docs.stripe.com/keys (test and live keys look different)
  - `ALPACA-PAPER`: https://docs.alpaca.markets/docs/paper-trading (paper and live use separate base URLs and keys)
- Cross-cutting bar for every item: never crash, never stall, point in time (P12), vendor-agnostic schemas, phone first, roles viewer, trader, admin, paper vs live always clear.
- Roles used below: viewer (reads own portfolios), trader (adds orders, tickets, alerts), admin (users, settings, totals of other users), first-time user (no users, empty lake, or a fresh account), operator (`service:cli` on the machine), token holder (MCP or script).
- States every read must handle: empty (200 with empty items), loading (a queued or running job), partial (some items failed), stale (data older than the last session), error (problem+json), success.

Interfaces in scope: 64 router modules under `src/stonks/api/routers/` (351 operations in `docs/api/rest.md`), the MCP server `src/stonks/mcp/` (218 tools in `docs/api/mcp-tools.json`, one resource), the Typer CLI `src/stonks/cli.py` plus 22 `cli_*.py` modules, the generated Angular client `web/src/app/api/generated/`, and the generated docs in `docs/api/`, `docs/site/` and the GitHub wiki.

## 1. REST foundations (CORE)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-CORE-1 | Every API route is a thin adapter over the service layer and holds no business logic. | must | existing | `api/app.py:1-7` docstring, routes call `services.*` (e.g. `routers/manual_orders.py:82-86`) | CLAUDE.md (one service layer) |
| REQ-API-CORE-2 | Route handlers that touch the lake or state are plain `def`, so a slow query never blocks the event loop. | must | existing | `api/app.py:3-6` | never stall |
| REQ-API-CORE-3 | Every response carries an `x-request-id` header, and the same id is on the one structured log line for that request. | must | existing | `api/app.py:187-223` | ZAL (flow id), CLAUDE.md (run_id correlation) |
| REQ-API-CORE-4 | The request log line holds method, path, status and duration and never headers or query strings. | must | existing | `api/app.py:188-191, 216-223` | OWASP-API, docs/security.md |
| REQ-API-CORE-5 | An incoming `X-Request-ID` from a trusted client is reused as the request id, so the console, MCP and CLI can tie their own logs to the server line. | could | new | `api/app.py:200` always mints a new id | ZAL (X-Flow-ID), AIP-155 |
| REQ-API-CORE-6 | Every response carries the CSP and basic security headers, error responses included. | must | existing | `api/app.py:139-141`, `api/csp.py`, `tests/integration/app/test_api_csp.py` | OWASP-API (API8 misconfiguration) |
| REQ-API-CORE-7 | A request whose Host header is not loopback, the bind address or an `allowed_hosts` entry is refused with 400. | must | existing | `api/app.py:135-138`, `tests/integration/app/test_api_allowed_hosts.py:29-38` | DNS rebinding guard |
| REQ-API-CORE-8 | CORS is off for the built console and allows only the Angular dev origin in the dev profile. | must | existing | `api/app.py:123-134`, `config.py:467-471` | OWASP-API |
| REQ-API-CORE-9 | JSON field names are snake_case domain terms, never vendor names (`change_pct`, not `change_p`). | must | partial | Rule in CLAUDE.md; no test walks `web/openapi.json` for camelCase or vendor field names | CLAUDE.md (vendor-agnostic), ZAL (snake_case) |
| REQ-API-CORE-10 | A contract test fails when any schema property in the OpenAPI spec is not snake_case or matches a known vendor field list. | should | new | Gap behind CORE-9 | ZAL, CLAUDE.md |
| REQ-API-CORE-11 | Adding a domain router needs no edit to a central list: routers are discovered from the package like strategies and risk rules. | could | new | `routers/__init__.py:1-2, 73-137` is a hand-kept list, so nothing of this is built (draft said partial). See Conflicts | CLAUDE.md (registries, not lists), P43, P44 |
| REQ-API-CORE-12 | Every operation has a stable `operation_id` used by the generated client. | must | existing | 352 `operation_id` uses over 331 route decorators in `routers/*.py`; `web/package.json` `api:generate` | ZAL (API first), AIP-136 |
| REQ-API-CORE-13 | Timestamps in requests and responses are ISO 8601 with a UTC offset, and dates are ISO dates. | must | partial | Pydantic models emit ISO; no contract test checks that every datetime field is timezone aware | ZAL (date and time formats), AIP-142 |
| REQ-API-CORE-14 | Money fields carry their currency code next to the amount, or the schema names the portfolio base currency. | should | partial | Per-portfolio currency exists (`tests/integration/app/test_base_currency.py`); not every money field names its currency in the schema | ZAL (money object), product-completeness decisions |
| REQ-API-CORE-15 | No JSON response contains `NaN` or `Infinity`: a non-finite number (empty Sharpe, zero-division ratio) is `null` and the schema marks the field nullable. | must | new | No guard found in `src/stonks/api` (no `allow_nan` or NaN handling); pandas results flow into views | RFC 8259 (JSON has no NaN), never crash |
| REQ-API-CORE-16 | Prices, quantities and money keep their full precision end to end (fractional shares, crypto to 8 decimals), and a test round-trips a fill through REST without change. | must | new | Not checked in this pass | data correctness, P41 |
| REQ-API-CORE-17 | A list or search with no matches answers 200 with empty `items` and `total` 0; 404 is only for a missing id. | must | partial | `Page` is tested (`test_api_pagination.py:65-97`); no rule test over routes for the empty case | ZAL (404 semantics), empty state |
| REQ-API-CORE-18 | Every read built from lake data says how fresh it is (`data_as_of`, the last bar or statement date used), so a client can show a stale marker. | must | partial | Some views echo `as_of` (LIST-6); no freshness field as a rule | P12, stale state |
| REQ-API-CORE-19 | A first-time install (no users) answers every `/api` route other than health, probes and bootstrap with 503 `not_configured` naming `stonks users bootstrap`, and a fresh account with an empty lake gets empty states, never 500. | must | partial | `routers/onboarding.py` serves the onboarding checklist; pre-bootstrap and empty-lake answers not checked by a test found in this pass | first-time user, never crash |

## 2. Authentication, roles and ownership (AUTH)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-AUTH-1 | Every `/api` route except health, probes and sign-in needs a credential: the session cookie with `X-CSRF-Token` on writes, or `Authorization: Bearer stk_...`. | must | existing | `api/deps.py:85-109, 119-138`, `routers/__init__.py:139-150`, `docs/api/rest.md` (Auth) | OWASP-API (API2) |
| REQ-API-AUTH-2 | Any non-GET request needs a principal whose credential may write, decided by HTTP method so a new route cannot forget it. | must | existing | `api/deps.py:119-138` | OWASP-API (API5) |
| REQ-API-AUTH-3 | Every mutating route declares one permission, and a test fails when one does not. | must | existing | `api/deps.py:256-272`, `tests/integration/app/test_api_permissions.py:76` | design accounts-and-modes section 8 |
| REQ-API-AUTH-4 | The OpenAPI spec lists the permission of each operation as `x-permission`, and the REST reference shows it in an Auth column. | must | existing | `api/app.py:175-180`, `tests/integration/app/test_api_permissions.py:90`, `docs/api/rest.md` | ZAL (API first) |
| REQ-API-AUTH-5 | A viewer can call every read the role allows and gets 403 `forbidden` on any write. | must | partial | Policy in `auth/policy.py:26-65`; trader vs admin is tested (`test_api_permissions.py:123`), no table test walks every write route as a viewer | PRODUCT.md (roles), OWASP-API (API5) |
| REQ-API-AUTH-6 | A trader can never read or change another user's portfolio, order, ticket, draft or alert through REST or MCP, and gets 404 for another user's id. | must | existing | `api/deps.py:234-251` `owned_portfolio_id`, `tests/integration/app/test_api_portfolio_scope.py`, `multiuser/test_mcp_isolation.py::test_mcp_tools_never_show_another_users_rows` | OWASP-API (API1 BOLA) |
| REQ-API-AUTH-7 | A personal API token has a name, chosen scopes, optional toolsets and optional expiry, is shown once, and can be listed and revoked. | must | existing | `docs/api/rest.md:61-63`, `TokenCreateRequest` (`expires_in_days`, `scopes`, `toolsets`), console `web/src/app/pages/profile/profile.page.html:206-207` | STRIPE-KEYS, OWASP-API |
| REQ-API-AUTH-8 | A token list shows last used time, expiry and revoked state per token. | should | existing | `auth/service.py:139-155` (`last_used_at`, `expires_at`, `revoked_at`) | owner expectation |
| REQ-API-AUTH-9 | New tokens get a default expiry of 365 days, and a token with no expiry is not allowed. | should | existing | `src/stonks/api/routers/auth.py` `TokenCreateRequest.expires_in_days` (default 365, no null); migration `src/stonks/store/migrations_sqlite/078_api_hardening.sql` gives older tokens an end date; `tests/integration/app/test_api_auth.py` | OWASP-API (API2), STRIPE-KEYS; Owner API2, ACCT4 (2026-12-06) |
| REQ-API-AUTH-10 | No API token can place, change or cancel an order on a real-money book: `orders.live` needs a fresh second factor, which a token never carries, so the answer is 401 `step_up_required`. | must | existing | `auth/policy.py:54, 104` (`ORDER_LIVE` rule has `step_up=True`), `mcp/tools/orders.py:88-90`, `multiuser/test_mcp_permissions.py:933`. Draft said partial and asked for a LIVE token marker; with step-up on the rule no token can reach live books, so the marker is moot unless the owner answers question 6 with yes | STRIPE-KEYS, ALPACA-PAPER, live-trading decisions; Owner API6: never, console with 2FA only (2026-12-06) |
| REQ-API-AUTH-11 | Actions that need a fresh second factor (auto mode, broker connect, kill switch resume, backup restore, a real-money manual order) answer 401 `step_up_required` to any token and work only from a fresh console session. | must | existing | `mcp/server.py:47-51`, `multiuser/test_mcp_permissions.py:933`, `api/errors.py:36-39` | P40, accounts-policy decisions |
| REQ-API-AUTH-12 | A lab worker token reaches only the lab worker routes. | must | existing | `api/deps.py:131-132, 141-147` (`confined`) | OWASP-API (API5) |
| REQ-API-AUTH-13 | Reads without a credential are allowed only when `open_reads_on_loopback` is on (dev profile) and the peer is loopback. | must | existing | `api/deps.py:112-116`, `config.py:474` default off | docs/security.md |
| REQ-API-AUTH-14 | `/metrics` needs the scrape token or a loopback peer, and the API token does not open it. | must | existing | `api/deps.py:318-349` | OWASP-API |
| REQ-API-AUTH-15 | Every write made with a token writes an audit row naming the user, the credential (session, token id, assistant or CLI) and, for status, risk and order changes, the reason. | must | partial | Halts, live stages, connections and status changes write audit rows (`routers/halts.py:5`, `routers/live.py:6`, `routers/connections.py:6`); `Principal.credential_id` exists (`auth/principal.py:58`) but `audit_log` inserts carry `actor` with no credential column (`accounts/audit.py:36`), so a leaked token's writes cannot be told apart | P41, OWASP-API (API9) |
| REQ-API-AUTH-16 | API tokens are stored only as a hash, compared in constant time, shown once at creation, and never logged or returned again. | must | existing | `auth/credentials.py:4-26` (SHA-256), `auth/service.py:404` (`hmac.compare_digest`), `auth/service.py:797` stores `token_hash` | OWASP-API (API2), STRIPE-KEYS |
| REQ-API-AUTH-17 | Disabling a user revokes their tokens and sessions at once, and a role change applies to that user's tokens on their next request. | must | partial | Disable revokes tokens (`routers/auth.py:519` docstring); no test found that a downgraded trader's token loses write rights on the next call | OWASP-API (API5) |
| REQ-API-AUTH-18 | An admin sees other users' portfolio totals only (`portfolio.totals`), never their positions, orders, tickets, drafts, journal or tokens, through REST or MCP. | must | partial | `Permission.PORTFOLIO_TOTALS` exists (`auth/policy.py:46`); no test found that an admin gets 404 on another user's detail reads | accounts-policy decisions (admin totals only), OWASP-API (API1) |
| REQ-API-AUTH-19 | Failed bearer token attempts are rate limited per client IP (same rule as sign-in), and token create, revoke and expiry are written to the audit log. | should | partial | 429 with `Retry-After` only on sign-in (`auth/errors.py:83-88`); token audit rows not confirmed | OWASP-API (API2, API4) |
| REQ-API-AUTH-20 | A user can see the last 20 uses of each of their tokens (time, IP, route group) to spot a leak. | could | new | Only `last_used_at` is kept (`auth/service.py:416`) | OWASP-API (API9), owner expectation |
| REQ-API-AUTH-21 | Sign-up, verify, resend, password reset request and reset confirm are the only unauthenticated writes. Each declares the permission `public`, and the route-table test (REQ-ACCT-ROLE-2) fails on any other unauthenticated write. | must | new | none | Intent review: ASVS 8.2.1 |

## 3. Errors and never crash (ERR)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-ERR-1 | Every error response is `application/problem+json` with `title`, `status`, `detail`, `instance` and a stable machine `code`. | must | existing | `api/errors.py:30-107`, OpenAPI rewrite `api/app.py:155-165` | RFC9457, ZAL, AIP-193 |
| REQ-API-ERR-2 | An unhandled exception answers 500 `internal_error` with no path, SQL or credential in the body, and the log line has configured secrets scrubbed. | must | existing | `api/errors.py:147-167` | OWASP-API, never crash |
| REQ-API-ERR-3 | A 422 lists field errors with location, message and type. | must | existing | `api/errors.py:137-145` | RFC9457, ZAL |
| REQ-API-ERR-4 | A refused promotion lists the failing go-live checks, and a refused manual order lists what each risk rule would do. | must | existing | `api/errors.py:45-49` | P41, docs/principles.md |
| REQ-API-ERR-5 | A missing optional block (broker, model, vendor key) answers 503 `not_configured` with a sentence that says what to set, never a 500. | must | existing | `api/errors.py:52-57, 78` | never crash |
| REQ-API-ERR-6 | Every `code` value the API can return is listed in one registry with its status and a plain sentence, and the console maps each to copy. | should | partial | Codes are spread over `api/errors.py:66-79` and error classes (`auth/errors.py:83`); no single list or test | ZAL (problem types), AIP-193 (ErrorInfo reason) |
| REQ-API-ERR-7 | `detail` is a plain sentence for any role, and raw errors appear only in `error_detail` fields returned to admins. | must | existing | CLAUDE.md (error columns), `jobs.error` vs `error_detail` | CLAUDE.md, OWASP-API |
| REQ-API-ERR-8 | A vendor or broker failure on one ticker or one portfolio never fails the whole request: the answer lists what worked and what failed. | must | partial | True for ingest runs (`tickers_ok`, `tickers_failed`); not checked across list routes that call brokers | CLAUDE.md (soft fail), never crash |
| REQ-API-ERR-9 | The lake busy case (DuckDB writer lock) answers 503 with `Retry-After`, never 500. | should | new | No lock mapping found in `api/errors.py` | CLAUDE.md (DuckDB one writer), RFC 9110 |
| REQ-API-ERR-10 | Every route that acts on many items (bulk ticket approve, multi-ticker ingest, broker sync of several accounts) answers one shape: `ok` items and `failed` items each with a plain reason. | should | new | Shapes differ per route (`tickers_ok`, `tickers_failed` on ingest only) | partial state, never crash |
| REQ-API-ERR-11 | A client that disconnects mid-write leaves either the whole write or none of it, and a repeat with the same idempotency key returns the stored result. | must | partial | Manual orders are keyed (`app/manual_orders.py:90-94`); other writes not checked | STRIPE-IDEM, data correctness |
| REQ-API-ERR-12 | A broker or vendor call inside a request has a 10 s timeout and answers 503 `upstream_unavailable` naming the provider, never the key, and never holds the request open. | should | partial | `src/stonks/app/upstream.py` `call_upstream` (10 s, 503 `upstream_unavailable` with `provider`) wraps broker connection connect and sync (`src/stonks/app/connections.py`); `tests/integration/app/test_api_hardening.py`. Live preview what-if and calendar checks are not wrapped yet | never stall, OWASP-API (API10); Owner API10 (2026-12-06) |

## 4. Lists, paging, filters and time (LIST)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-LIST-1 | Every record list answers a `Page` with `items`, `total`, `limit` and `offset`, and only catalogs answer a plain list. | must | existing | `app/pagination.py:11-15`, `tests/integration/app/test_api_pagination.py:65-97` | ZAL (pagination), AIP-158 |
| REQ-API-LIST-2 | `limit` defaults to 50 and a value over 500 answers 422. | must | existing | `api/deps.py:359-370`, `config.py:497-498` | OWASP-API (API4) |
| REQ-API-LIST-3 | Fast-growing lists (orders, fills, audit log, jobs, notifications, trials) offer cursor paging that stays stable while new rows arrive. | should | new | Offset only; new rows shift pages | ZAL (prefer cursor), AIP-158 |
| REQ-API-LIST-4 | List filters and sort use one documented syntax across routes (field names, `since`, `until`, `sort`). | could | partial | Filters exist per route; no shared convention or test | AIP-160, AIP-132 |
| REQ-API-LIST-5 | Every read of revisable data (statements, macro, fund holdings, sectors, universe members, factor values) takes `as_of` and returns the version known at that time. | must | partial | `as_of` on 11 routers (`market.py:78-83`, `universes.py`, `factors.py`, `screener.py`, `tax.py`, ...); no test lists the revisable reads and checks each takes `as_of` | P12, P14, CLAUDE.md (point in time) |
| REQ-API-LIST-6 | A response built from point-in-time data states the `as_of` it used. | should | partial | Some views echo `as_of`; no rule | P12 |
| REQ-API-LIST-7 | Bars and prices returned over REST are split- and dividend-adjusted by default, and the field or a flag says which. | should | partial | Lake adjusts for research (P13); the API contract does not label it per response | P13 |
| REQ-API-LIST-8 | Large exports stream CSV with a fixed column order and a header row. | should | existing | `routers/exports.py:1-31` (`text/csv`) | ZAL |
| REQ-API-LIST-9 | Every paged list has a deterministic default sort ending in a unique tiebreaker (id), so offset paging never repeats or skips a row with equal keys. | should | new | Not checked per route | AIP-158, data correctness |
| REQ-API-LIST-10 | Exports are limited to the caller's own portfolios, and CSV cells that start with `=`, `+`, `-` or `@` are escaped so a spreadsheet does not run them. | must | new | `routers/exports.py` streams CSV; no formula escaping found | OWASP CSV injection, OWASP-API (API1) |

## 5. Long work, jobs and streams (JOBS, never stall)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-JOBS-1 | Any work that can take over about 2 s (backtest, lab run, ingest, tearsheet, research, backfill top-up) is queued as a job and the call returns the job at once. | must | existing | `docs/api/rest.md:44, 168, 210, 214` return `Job` | AIP-151, never stall (cross-cutting bar) |
| REQ-API-JOBS-2 | Starting a job answers 202 Accepted with the job, not 200. | could | partial | Only `routers/schedule.py:44` uses 202 | AIP-151, ZAL (202 for async) |
| REQ-API-JOBS-3 | A job can be read, listed, cancelled, and streamed as server-sent events with progress, heartbeats and a final `end` event. | must | existing | `routers/jobs.py:56-173` | AIP-151 |
| REQ-API-JOBS-4 | A job stream closes itself after `sse_max_stream_seconds` (default 3600) with an `end` event that says why. | must | existing | `routers/jobs.py:139-173`, `config.py:493` | never stall |
| REQ-API-JOBS-5 | A reconnecting stream client sending `Last-Event-ID` resumes after that event and does not miss the final state. | should | partial | Events carry `id=seq` (`routers/jobs.py:158-173`) and CORS allows the header (`api/app.py:133`); the route does not read it | HTML SSE spec https://html.spec.whatwg.org/multipage/server-sent-events.html |
| REQ-API-JOBS-6 | A stream token is scoped to one job and expires after 300 s by default. | must | existing | `api/deps.py:174-195`, `config.py:494-496` | OWASP-API |
| REQ-API-JOBS-7 | Concurrent heavy jobs are capped (`max_concurrent_jobs`, default 2) and extra jobs wait in a visible queue with a position. | must | partial | Cap at `config.py:491`; queue position is not in the `Job` view | never stall |
| REQ-API-JOBS-8 | A job cut off by a crash or restart is marked failed with a plain reason on the next start. | must | existing | `api/app.py:84-89` (`recover_interrupted`) | never crash |
| REQ-API-JOBS-9 | Every synchronous route has a server-side time budget, and on overrun answers 503 `timeout` instead of holding the connection. | should | new | No per-request budget in `api/app.py` | never stall, OWASP-API (API4) |
| REQ-API-JOBS-10 | A job's state is one of a closed set (queued, running, succeeded, failed, cancelled, interrupted), listed as an enum in the contract with start, end and progress fields. | must | partial | States exist (`routers/jobs.py`, `recover_interrupted`); the closed set is not checked against the contract in this pass | AIP-151, loading state |
| REQ-API-JOBS-11 | A trader or viewer lists, reads, streams and cancels only their own jobs; an admin sees all. | must | partial | `cancel_job` takes the principal (`routers/jobs.py:77-82`); no cross-user job test found | OWASP-API (API1) |
| REQ-API-JOBS-12 | Cancelling a finished job returns the job unchanged (or 409 `already_finished`), never 500, and a second cancel is a no-op. | should | partial | Cancel route exists (`routers/jobs.py:77-82`); repeat case not tested | never crash |
| REQ-API-JOBS-13 | Finished job rows and logs are kept for 30 days, then pruned by a scheduled job, and a pruned id answers 404 with `job_expired`. | should | existing | `src/stonks/app/jobs.py` `JobStore.prune` and `JobExpired` (404 `job_expired`), daily `api_housekeeping` job (`src/stonks/app/housekeeping.py`, `[api] job_retention_days`); `tests/integration/app/test_api_hardening.py` `test_finished_jobs_older_than_30_days_are_pruned_and_answer_job_expired` | ops hygiene; Owner API12 (2026-12-06) |

## 6. Writes, idempotency and real money (WRITE)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-WRITE-1 | A manual order takes a client idempotency key, and the same key places the order once. | must | existing | `app/manual_orders.py:90-94`, `routers/manual_orders.py:42` | STRIPE-IDEM, ZAL (idempotency) |
| REQ-API-WRITE-2 | Every POST that creates a record or queues work (job start, ticket approve, alert create, cash flow, import commit) accepts an `Idempotency-Key` header, the console always sends one (the server requires it on console requests), scripts may omit it, and a repeat within 24 h returns the first answer. | should | existing | `src/stonks/api/idempotency.py` middleware over `src/stonks/app/idempotency.py` (24 h, per user, `idempotency_key_reused`, `idempotency_key_required` on console POSTs); console `web/src/app/core/http/interceptors.ts` `idempotencyInterceptor`; `tests/integration/app/test_api_hardening.py`, `tests/integration/app/test_api_auth.py` `test_the_console_must_send_an_idempotency_key_on_every_post`, `web/src/app/core/http/idempotency.spec.ts` | STRIPE-IDEM, ZAL, AIP-155; Owner API4 (2026-12-06) |
| REQ-API-WRITE-3 | Updates to shared records (strategy params, settings, universes, watchlists, playbooks) use an `ETag` and `If-Match`, and a stale write answers 412. | could | new | No ETag handling in `src/stonks/api` | AIP-154, ZAL (optimistic locking) |
| REQ-API-WRITE-4 | Status, risk and order changes take a reason, and a missing reason answers 422. | must | partial | Status, halts and manual orders take reasons (`app/manual_orders.py:89`, `routers/halts.py:95-97`); not checked for every such route | P41 |
| REQ-API-WRITE-5 | Every order, ticket, preview and portfolio response carries `mode` (notify, paper, approve, auto) and a `live` boolean, so no client has to infer paper vs live. | must | partial | Preview has `live` (`mcp/tools/orders.py:88`); not a rule across views | PRODUCT.md (PAPER or LIVE stamp), ALPACA-PAPER |
| REQ-API-WRITE-6 | A write to a real-money book through REST needs a fresh second factor and is refused from MCP and the assistant. | must | existing | `mcp/tools/orders.py:88-90`, `mcp/server.py:47-51`, `multiuser/test_mcp_permissions.py:933` | live-trading decisions, P39 |
| REQ-API-WRITE-7 | A write while a kill switch or halt covers the portfolio answers 409 with the halt id and scope. | must | partial | Halts block orders in the service; the problem body has no halt field | P40 |
| REQ-API-WRITE-8 | Destructive deletes (portfolio, universe, token, conversation) answer 204 and are idempotent: a second delete is 204 or 404, never 500. | should | partial | Not tested as a class | ZAL (DELETE), never crash |
| REQ-API-WRITE-9 | There are no per-person rate limits; one safety ceiling of 600 requests a minute per credential (reads and writes, a setting) stops runaway scripts and answers 429 with `Retry-After`. | must | existing | `src/stonks/api/limits.py` (429 `rate_limited` with `Retry-After`, reads and writes); `tests/integration/app/test_api_hardening.py` `test_writes_count_too_and_zero_turns_the_ceiling_off` | OWASP-API (API4), ZAL (429), RFC 9110; Intent review (was should); Owner API3, S6 (2026-12-06) |
| REQ-API-WRITE-10 | While the in-app backfill or another job holds the lake writer, API writes queue on the `lake_write` lane and finish, or answer 503 with `Retry-After` after a set wait; they never fail with a DuckDB lock error. | must | partial | Backfill writes through the lane (`app/backfill_job.py`, CLAUDE.md); not checked for every lake-writing route; see ERR-9 | CLAUDE.md (one writer), never stall |
| REQ-API-WRITE-11 | A write blocked by a role, halt, live stage or step-up rule is audited as a refusal with the reason code, so the history shows attempts, not only successes. | should | new | Refusals answer problem+json; no refusal audit rows found | P41, OWASP-API (API9) |

## 7. Contract, client and versioning (CONTRACT)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-CONTRACT-1 | The OpenAPI contract is built from pure defaults and checked in as `web/openapi.json`, and a test fails when it is stale. | must | existing | `api/openapi.py:20-37`, `tests/integration/app/test_openapi_contract.py:39` | ZAL (API first) |
| REQ-API-CONTRACT-2 | Every `$ref` in the contract resolves. | must | existing | `test_openapi_contract.py:48` | OpenAPI 3.1 |
| REQ-API-CONTRACT-3 | The console's client and permission map are generated from the contract, and CI fails when the generated files are stale. | must | existing | `web/package.json:14-15`, `.github/workflows/ci.yml:267` | ZAL (API first) |
| REQ-API-CONTRACT-4 | Server-sent event payloads are typed in the contract (job events and assistant events). | must | existing | `api/app.py:166-174` | ZAL |
| REQ-API-CONTRACT-5 | CI flags a breaking change (removed path, removed or retyped field, new required input) against the last release tag, and a breaking change needs an owner note in the changelog. | should | new | Only staleness is checked | AIP-180, ZAL (compatibility) |
| REQ-API-CONTRACT-6 | A deprecated route or field is marked `deprecated` in the contract, answers with `Deprecation` and `Sunset` headers, and stays for at least one minor release. | should | partial | Deprecated names exist only in docstrings (`routers/halts.py:80` `flatten`) | RFC 9745 https://www.rfc-editor.org/rfc/rfc9745, RFC 8594, ZAL |
| REQ-API-CONTRACT-7 | The API version is the app version in the contract and `GET /api/health`, and a client can read it without a credential. | must | existing | `api/app.py:92-98`, `routers/health.py:38` | AIP-185 |
| REQ-API-CONTRACT-8 | The REST path carries no version prefix while all clients ship with the server, and a `/api/v2` is added only for a breaking change an outside script depends on. | could | existing | No `/api/v1` in `src/stonks/api`; see Conflicts | AIP-185, ZAL (avoid versioning) |
| REQ-API-CONTRACT-9 | A new enum value in a response (a new job state, order status or mode) is listed in the changelog, and the console shows an unknown value as plain text instead of failing. | could | new | Generated client types are closed unions; no fallback rule | AIP-180, ZAL (extensible enums) |

## 8. MCP server (MCP)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-MCP-1 | `stonks mcp` serves MCP over stdio and talks only to the running REST API, never to the stores. | must | existing | `mcp/entry.py:79-99`, `mcp/server.py:36-37` | CLAUDE.md, MCP |
| REQ-API-MCP-2 | MCP logs go to stderr so stdout carries only protocol messages. | must | existing | `mcp/entry.py:3-4, 31-33` | MCP (stdio transport) |
| REQ-API-MCP-3 | Every tool acts as the owner of its personal token, sees only that user's portfolios, and `whoami` shows user, role and scopes. | must | existing | `mcp/server.py:47-49`, `mcp/toolsets.py:264-265`, `multiuser/test_mcp_isolation.py` (`test_tokens_act_as_their_owner`, `test_mcp_tools_never_show_another_users_rows`) | OWASP-API (API1) |
| REQ-API-MCP-4 | Every tool enforces the permission of the REST route it calls, and a test fails when a tool has no permission case. | must | existing | `multiuser/test_mcp_permissions.py:871-889` | OWASP-API (API5) |
| REQ-API-MCP-5 | A token limited to toolsets registers only those tool groups plus `whoami`, and when the API cannot say, only `whoami` stays. | must | existing | `mcp/server.py:64-68`, `mcp/entry.py:57-76`, `tests/integration/app/test_api_toolsets.py:44-77` | MCP security best practices https://modelcontextprotocol.io/specification/2026-07-28/basic/security_best_practices |
| REQ-API-MCP-6 | Every tool carries annotations (read only, destructive, idempotent, open world) that match what it does. | must | existing | `mcp/tools/common.py:24-55`, `tests/unit/test_mcp_docs.py:24` | MCP (tool annotations) |
| REQ-API-MCP-7 | Guarded tools (status changes, draft register, enable, disable, model swaps, broker sync, manual orders, ticks) return a preview and change nothing without `confirm=true`. | must | existing | `mcp/guards.py:119-245`, `tests/unit/test_mcp_guards.py`, `tests/unit/test_mcp_preview_envelope.py`, `tests/unit/test_mcp_docs.py:35` | MCP (human in the loop), P41 |
| REQ-API-MCP-8 | `run_tick` defaults to a dry run, and a real tick is refused unless the API reports a simulated or paper broker, with unknown treated as live. | must | existing | `mcp/guards.py:122-141`, `mcp/server.py:44-46` | P39, fail closed |
| REQ-API-MCP-9 | No tool changes broker settings or configuration, enables live trading, or does a step-up action. | must | existing | `mcp/server.py:23, 45-51`, `multiuser/test_mcp_permissions.py:933` | live-trading decisions |
| REQ-API-MCP-10 | The MCP client refuses to send a token over plain http to a non-loopback host and refuses credentials in the URL. | must | existing | `mcp/client.py:82-88`, `tests/unit/test_mcp_config.py` | OWASP-API, MCP security best practices |
| REQ-API-MCP-11 | API failures become tool errors whose text never contains the token, and the API being down is a clear "API unavailable" error. | must | existing | `mcp/tools/common.py:233-251`, `mcp/client.py:136-145`, `tests/unit/test_mcp_client.py:122` | never crash |
| REQ-API-MCP-12 | `wait_for_job` gives up after a capped time (`max_wait_seconds`, default 600) and returns the job's last state. | must | existing | `mcp/tools/jobs.py:496-499`, `mcp/server.py:57` | never stall |
| REQ-API-MCP-13 | Renamed tools keep their old names as deprecated aliases, reads are `get_*` or `list_*` and queued work is `run_*`. | should | existing | `mcp/tools/common.py:289-310` | MCP, AIP-190 naming |
| REQ-API-MCP-14 | Every tool declares an `outputSchema` and returns `structuredContent` that matches it, plus the same JSON as text. | should | partial | Tools return plain dicts; the reference `docs/api/mcp-tools.json` holds no output schemas | MCP tools (output schema) |
| REQ-API-MCP-15 | Long tools (`wait_for_job`, `run_*` with wait) send progress notifications and stop on client cancellation. | should | new | No progress or cancellation handling found in `mcp/` | MCP utilities (progress, cancellation) |
| REQ-API-MCP-16 | The server advertises the MCP protocol revision it supports, and the `mcp` SDK pin is checked against the current revision (2026-07-28) at each release. | should | partial | `pyproject.toml:20` `mcp>=2.3.0`; no release check | MCP changelog 2026-07-28 |
| REQ-API-MCP-17 | MCP resources cover every portfolio the user owns (`stonks://portfolios/{id}/summary`), not only the default book, and each states PAPER or LIVE. | should | partial | One resource `stonks://portfolio/summary` over `/api/portfolio` (`mcp/server.py:76-96`), no mode field | MCP resources, PRODUCT.md |
| REQ-API-MCP-18 | Every tool result about a portfolio, order or ticket carries the portfolio's mode and `live` flag. | must | partial | Order preview carries `live`; reads do not as a rule | PRODUCT.md (paper vs live clarity) |
| REQ-API-MCP-19 | The server offers MCP prompts for the common flows (morning check, why did X trade, compare strategies) built only from read tools. | should | existing | `mcp/prompts.py` (`PROMPTS`, `register_prompts`), `tests/unit/test_mcp_prompts.py` | MCP prompts; Owner API9: yes (2026-12-06) |
| REQ-API-MCP-20 | The in-app assistant builds its tools through the same `build_server` with the same toolset filter as `stonks mcp`. | must | existing | `mcp/toolsets.py:251-253`, `test_api_toolsets.py:77` | P44 (one source of truth) |
| REQ-API-MCP-21 | Each tool group has a short label and one plain sentence shown when a person limits a token. | should | existing | `mcp/toolsets.py:276-345` | MCP security best practices (least privilege) |
| REQ-API-MCP-22 | A remote MCP over Streamable HTTP with OAuth lets a phone or claude.ai reach the tools, listening only on the Tailscale interface, and stdio stays available on the home PC. | should | existing | `mcp/remote/` (`app.py`, `oauth.py`, `network.py`, `settings.py`), `stonks mcp --remote`, `tests/unit/test_mcp_remote.py`. Reachable from clients on a tailnet device; claude.ai connects from Anthropic's cloud, which is off the tailnet | MCP authorization https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization; Owner API5 (2026-12-06) |
| REQ-API-MCP-23 | Tool results are capped at 50 rows or 64 KB with a truncation note and the paging input to get more, so one call never floods the model context. | should | existing | `mcp/result_cap.py` (`cap_result`, `install_result_cap` in `build_server`), `tests/unit/test_mcp_result_cap.py`, `tests/unit/test_mcp_remote.py` | MCP tools, never stall; Owner API11 (2026-12-06) |
| REQ-API-MCP-24 | Free text from outside sources in tool results (news, vendor names, imported CSV notes, other users' labels) is marked as data, and tool descriptions say so, to blunt prompt injection. | should | new | No marking found | MCP security best practices, OWASP LLM01 |
| REQ-API-MCP-25 | Every tool call through the API is logged once with tool name, user, duration and outcome, never with argument values that may carry secrets. | should | partial | REST request log covers the underlying call (CORE-3, CORE-4); no tool name on the line | OWASP-API (API9) |

## 9. Command line (CLI)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-CLI-1 | `stonks --help` and every subcommand's `--help` describe the command in plain words, and no help text leaks roadmap numbers or eats bracketed words. | must | existing | `tests/integration/test_cli_help_text.py:43-75` | CLIG (help) |
| REQ-API-CLI-2 | A bad option value (date, asset class, tickers) is a usage error with exit code 2, never a traceback. | must | partial | `cli.py:46-60` validators, `cli.py:124, 255`; the `cli_*` modules share `src/stonks/cli_common.py` (`call` maps service, permission and validation errors, `parse_day`, `require_day`, `split_csv`), tested in `tests/unit/test_cli_common.py` with bad dates for `stonks options` and `stonks registry retrain`; no test runs every command with bad input | CLIG (errors), never crash |
| REQ-API-CLI-3 | A command that fails exits non-zero (1 for a failed check, 2 for bad usage), and `stonks health` exits 1 when unhealthy so a scheduler can alert. | must | existing | `cli.py:1170-1209` | CLIG (exit codes) |
| REQ-API-CLI-4 | Every list or show command offers `--json` that prints machine output to stdout and nothing else. | should | partial | `--json` in 6 modules (`cli_backfill`, `cli_factors`, `cli_journal`, `cli_lab_verify`, `cli_live`, `cli_tca`), `--json-out F` in `cli.py:1898, 2173`; missing in `cli.py` lists, orders, tickets, screener, calendars, tax and others | CLIG (output) |
| REQ-API-CLI-5 | Errors and progress go to stderr, results to stdout. | should | partial | Errors print through Rich `Console()` to stdout (`cli.py:1200-1208`) | CLIG (output) |
| REQ-API-CLI-6 | Color is off when `NO_COLOR` is set or stdout is not a terminal. | should | partial | Relies on Rich defaults; no test runs a command with `NO_COLOR` or a pipe (draft said existing on library behaviour alone) | CLIG, https://no-color.org |
| REQ-API-CLI-7 | Passwords are read from an environment variable or a no-echo prompt, never an option. | must | existing | `cli.py:1339, 1379, 1397, 1417` | CLIG (secrets), docs/security.md |
| REQ-API-CLI-8 | Real-money and trading-resume actions need a typed phrase (`PLACE LIVE ORDER`, `RESUME TRADING`, `APPROVE TICKETS`, the stage name), and no flag skips it. | must | existing | `cli_orders.py:67`, `cli.py:2418-2431`, `cli_tickets.py:164`, `cli_live.py:404` | CLIG (dangerous actions), P40 |
| REQ-API-CLI-9 | A non-live confirmation can be skipped with `--yes`, and with no TTY and no `--yes` the command refuses instead of waiting for input. | must | partial | `--yes` on `cli_execution.py:267-283` and `universe delete`; no check for a missing TTY, so a scheduled run can hang on a prompt | CLIG (interactivity, `--no-input`), never stall |
| REQ-API-CLI-10 | Every CLI write while `stonks serve` holds the lake goes through the API (like `stonks ingest backfill --server`), never a DuckDB traceback. | must | partial | `src/stonks/cli_forward.py`: `stonks ingest prices` (with tickers or an exchange) and `stonks tick` hand their work to the app as a job while it holds the lake; any other command gets `src/stonks/store/lake.py` `LakeLocked` and `src/stonks/cli.py` `main` prints one sentence (console, API or `--server`), exit 2, never a traceback (`tests/unit/test_cli_lake_locked.py`). Backfill and backup already use `--server`. Other write commands do not forward yet | CLAUDE.md (one writer), never crash; Owner API8 (2026-12-06) |
| REQ-API-CLI-11 | The CLI acts as the operator (`service:cli`, admin) by default, `--user` limits it to that user's portfolios, and every write it makes is audited with that actor. | must | existing | `cli_orders.py:4-7, 27-29`, `auth/service.py:1043-1096` | P41, PRODUCT.md |
| REQ-API-CLI-12 | Every CLI command that changes data has a REST route or MCP tool for the same service call, and the reverse is listed in one parity table. | should | partial | `tests/unit/test_mcp_ingest_parity.py` covers ingest only | P44, CLAUDE.md (one service layer) |
| REQ-API-CLI-13 | A long CLI command shows progress on stderr at least every 10 s and can be stopped with Ctrl+C, leaving a resumable state. | should | partial | Backfill and lab show progress; no rule across commands | CLIG (robustness), never stall, user rule (restartable) |
| REQ-API-CLI-14 | A mistyped subcommand suggests the closest valid one. | could | existing | Typer and Click suggest close matches (`src/stonks/cli.py` is a Typer app) | CLIG (help) |
| REQ-API-CLI-15 | Shell completion can be installed with one command. | could | existing | Typer `--install-completion` (`src/stonks/cli.py` is a Typer app) | CLIG |
| REQ-API-CLI-16 | Status in CLI output is always a word (OK, FAILED, LIVE, PAPER, HALTED), never color alone, so screen readers and `NO_COLOR` users get the same meaning. | should | partial | Many tables print words; not a checked rule | WCAG 2.2 SC 1.4.1 (use of color), CLIG |
| REQ-API-CLI-17 | A prompt-only flow (typed phrase, password) refuses with exit 2 and one line when stdin is not a TTY, as `cli_tickets.py:51` already does. | must | partial | `cli_tickets.py:51` checks `isatty`; other prompts (`cli.py:2418-2431`, `cli_orders.py:67`, `cli_live.py:404`) not confirmed. Pairs with CLI-9 | CLIG (`--no-input`), never stall |
| REQ-API-CLI-18 | The exit codes of all commands are listed in one table in the docs (0 ok, 1 failed check, 2 usage, 3 lake busy, 130 interrupted). | could | new | Codes are set per command | CLIG (exit codes) |

## 10. Documentation and wiki (DOCS)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-DOCS-1 | The REST reference `docs/api/rest.md` is generated from the contract, deterministic, and a test fails when it is stale. | must | existing | `api/docs.py`, `tests/unit/test_api_docs.py:108-119` | ZAL (API first) |
| REQ-API-DOCS-2 | The MCP reference (`mcp-tools.md` and `.json`) lists every tool, its inputs, hints and the confirm flag, holds no local paths or tokens, and a test fails when it is stale. | must | existing | `mcp/docs.py`, `tests/unit/test_mcp_docs.py:24-79` | MCP |
| REQ-API-DOCS-3 | CI regenerates the contract and both references and fails on drift, then publishes the HTML site to GitHub Pages and syncs the references to the wiki on merge to main. | must | existing | `.github/workflows/docs.yml:31-74`, `docs/site/` | docs-always-current memory |
| REQ-API-DOCS-4 | Each REST tag has a short page with one worked example (curl with a token) per common flow: read the day, start a backtest and follow it, place a paper order. | should | new | `rest.md` is tables only | ZAL, Stripe-style docs |
| REQ-API-DOCS-5 | The wiki guides and glossary are checked against each release, and the check is a release checklist item. | should | partial | `docs/release-1.0.md:86, 106` says they need a manual read | release-1.0 |
| REQ-API-DOCS-6 | `docs/mcp.md` says how to set up Claude Desktop and Claude Code with a limited personal token, and warns that the shared `STONKS_API_TOKEN` acts as admin. | must | existing | `docs/mcp.md:3-92`, `mcp/entry.py:84-89` | MCP security best practices |
| REQ-API-DOCS-7 | The docs site pages (`docs/site/*.html`) read on a 360 px phone with no horizontal page scroll, and wide tables scroll inside their own box. | should | partial | Not checked; `rest.md` tables have 6 columns | ui-mobile-responsive memory, PRODUCT.md |
| REQ-API-DOCS-8 | Docs are plain short English with no em dashes, and generated pages follow the same rule. | must | partial | Rule in CLAUDE.md; no lint over `docs/` | CLAUDE.md, docs-style memory |
| REQ-API-DOCS-9 | The docs list each error `code` with its meaning and what to do (from REQ-API-ERR-6). | should | new | No error catalog page | ZAL (problem types) |
| REQ-API-DOCS-10 | The docs site meets WCAG 2.2 AA: one h1 per page, heading order, alt text on every diagram, 4.5:1 text contrast, and keyboard reachable navigation. | should | new | Console pages have axe checks (`tests/e2e/test_accessibility.py`); `docs/site/` has none | WCAG 2.2 AA |
| REQ-API-DOCS-11 | Every command shown in a guide is checked in CI against the real CLI help, so a renamed option fails the build. | could | new | No snippet check found | docs-always-current memory |

## 11. Phone-first and console use of the API (MOB)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-MOB-1 | The console's first screen on a phone (Today) loads in at most 3 API calls with a summed payload under 200 KB. | should | new | Not measured; `tools/api_load.py` exists for load tests | PRODUCT.md (phone use), web.dev https://web.dev/articles/vitals |
| REQ-API-MOB-2 | Token management (create, copy once, revoke) works on a phone with 44 px targets. | should | partial | `profile.page.html:206-207`; no phone e2e for it found | ui-mobile-responsive memory |
| REQ-API-MOB-3 | Read routes used by the console support `ETag` and `If-None-Match`, so a phone on a weak link gets 304 for unchanged data. | could | new | No ETag in `src/stonks/api` | ZAL (caching), AIP-154 |
| REQ-API-MOB-4 | The console retries a failed read with backoff up to 3 times, and never retries a write unless that write carried an idempotency key. | should | partial | Write keys only on manual orders (see WRITE-2, which owns the server side); no shared retry rule in the console client found | STRIPE-IDEM, never stall; Owner API4: the console always sends a key (2026-12-06) |
| REQ-API-MOB-5 | When a job stream drops (phone sleeps, network switch), the console falls back to polling `GET /api/jobs/{id}` at most every 5 s and shows the final state. | should | partial | SSE has ids (JOBS-5); fallback not confirmed | never stall, phone first |
| REQ-API-MOB-6 | The console's token page and job pages pass the axe checks on the phone viewport. | should | partial | `tests/e2e/test_accessibility.py` visits every route on desktop and phone; it covers these pages only if they are in its route list, not confirmed | WCAG 2.2 AA, ui-mobile-responsive memory |

## 12. Operations and limits (OPS)

| ID | Requirement | Priority | Status | Evidence or gap | Source |
|---|---|---|---|---|---|
| REQ-API-OPS-1 | `GET /api/health` is a public liveness probe, and the schedule router has liveness and readiness probes (state migrated, lake present). | must | existing | `routers/health.py:38`, `routers/schedule.py:61-77` | Kubernetes probes, deploy.md |
| REQ-API-OPS-2 | `/metrics` exposes request counts and latency per route and status, job queue depth and stream counts. | should | partial | `/metrics` exists (`routers/schedule.py:83`), stream and engine families tested (`test_api_stream.py:84-99`); per-route latency not confirmed | OWASP-API (API9) |
| REQ-API-OPS-3 | Request bodies over 10 MB (uploads 50 MB) answer 413 `too_large`. | should | existing | `src/stonks/api/limits.py` `BodyLimitMiddleware` (10 MB, 50 MB for multipart and `UPLOAD_PATHS`, streamed bodies counted); `tests/integration/app/test_api_hardening.py` `test_a_body_over_the_cap_is_413_too_large` | OWASP-API (API4); Owner API7 (2026-12-06) |
| REQ-API-OPS-4 | Every route, tool and command is listed in one inventory with its permission, and a test fails when an inventory entry has no route. | should | partial | `test_api_permissions.py:101` (public allowlist not stale), `test_mcp_permissions.py:871`; CLI not covered | OWASP-API (API9 inventory) |
| REQ-API-OPS-5 | Shutdown stops the scheduler, cancels queued jobs, asks running lab runs to stop, and logs `api.stopped`. | must | existing | `api/app.py:79-90` | never crash |
| REQ-API-OPS-6 | On the full lake on the owner's home PC, read routes used by the Today screen answer in p95 under 300 ms, `GET /api/health` under 50 ms, and job start under 500 ms, measured by `tools/api_load.py` as a release check that warns and does not block. | should | partial | `tools/api_load.py` exists; no budget or release gate | performance, phone first; Owner API13, PERF (2026-12-06) |
| REQ-API-OPS-7 | With 10 concurrent signed-in users and 2 running jobs, read p95 stays within 1.5 times the single-user figure. | should | new | Not measured | deployment decisions (several traders) |
| REQ-API-OPS-8 | The readiness probe stays false until migrations and the lake open finish, and the API is ready within 60 s of start on the full lake. | should | partial | Probes exist (`routers/schedule.py:61-77`); start time not measured | deploy.md |
| REQ-API-OPS-9 | API, MCP and CLI logs carry user ids, never emails, passwords, tokens or account numbers. | must | partial | Request log omits headers and queries (CORE-4) and errors scrub secrets (ERR-2); no test scans log output for emails or account numbers | privacy, OWASP-API |
| REQ-API-OPS-10 | A backup restore keeps token hashes and the audit log, and the restore notice tells each user whether their tokens still work. | could | new | Not checked | ops, P41 |

## Conflicts resolved

- P49 "never crash, never stall" is now in `docs/principles.md` (PR #101); rows citing "never stall (cross-cutting bar)" mean P49. P45 (parallelism) was also cited for never stall and was removed there, since it is about parallel grain, not stalls.
- AUTH-10 vs owner question 6: the draft asked for a LIVE marker on tokens, but `orders.live` already needs step-up, which tokens never have. Resolved: AUTH-10 states today's rule as existing; a LIVE marker returns only if the owner allows token live trading.
- MOB-4 duplicated WRITE-2 (idempotency keys on creates). Resolved: WRITE-2 owns the server rule, MOB-4 now covers the console retry rule.
- ERR-9 and WRITE-10 both cover the DuckDB lock. ERR-9 is the error mapping, WRITE-10 is the queueing rule; both stand.
- Registries, not lists (CLAUDE.md, P43, P44) vs `routers/__init__.py:1-2`, which says "one module + one entry in API_ROUTERS". Resolved: REQ-API-CORE-11 is could, because the list also sets mount order and auth group. A discovered registry that keeps the auth group per module would satisfy both.
- Versioning: Google AIP-185 wants a major version in the path, Zalando prefers no versioning and compatible change. Resolved: no prefix while the console, MCP and CLI ship with the server (REQ-API-CONTRACT-8), plus a breaking change check (CONTRACT-5) and deprecation headers (CONTRACT-6).
- Offset vs cursor paging: Zalando and AIP-158 prefer cursors, the code uses offset everywhere with a tested `Page`. Resolved: offset stays, cursor only for fast-growing lists (LIST-3, should).
- Job start status: AIP-151 and Zalando suggest 202, the code returns 200 with the `Job`. Resolved: could (JOBS-2), since the generated client already handles 200 and a change breaks the contract.
- CLI as admin vs roles: the shell runs as `service:cli` with every right. This is kept, since a shell user owns the machine; `--user` gives role limits (CLI-11).
- MCP SSE resumability: MCP 2026-07-28 removed `Last-Event-ID` from its own transport, but REQ-API-JOBS-5 is about the REST job stream used by the console, where resume still helps a phone on a weak link. Both stand.
- Real-money orders from MCP: the MCP spec allows human-in-the-loop confirmation, the owner rule says the assistant only drafts. Resolved: MCP refuses all real-money writes (WRITE-6, MCP-9), not only asks for confirm.

## Out of scope

- The console pages themselves (layout, copy, charts): covered by the console area.
- The assistant chat behaviour: covered by `agentic-chat/requirements.md`. Only the shared tool layer is here (MCP-20).
- Broker APIs and vendor APIs Stonks calls out to: covered by the execution and ingest areas.
- Auth internals (passwords, TOTP, sessions, recovery codes): covered by the security and accounts area. Only how interfaces apply them is here.
- Billing, an outside developer program and webhooks for third parties.
- GraphQL, gRPC and a public SDK on PyPI or npm.
