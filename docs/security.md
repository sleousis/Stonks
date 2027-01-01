# Sign-in and access

How people and scripts prove who they are, and what each one may do. Design: `docs/design/accounts-and-modes.md` sections 2, 3 and 8. Code: `src/stonks/auth/`.

What an attacker could do, and which controls are missing: [threat model](threat-model.md). A lost phone, a leaked token or a break-in: [security incident runbook](runbooks/security-incident.md).

## Who can call the API

```mermaid
flowchart LR
  B[Browser] -- session cookie + X-CSRF-Token --> P[Principal]
  S[Script or MCP] -- Bearer stk_... --> P
  L[Old setups] -- Bearer STONKS_API_TOKEN --> P
  P --> R[Policy: role, scopes, step-up]
  R --> A[Route and service]
```

Every request becomes one `Principal`: the user, their role, the scopes of the credential, and whether the second factor was checked in the last 10 minutes.

Only health, the probes and the sign-in routes are open. Everything else needs a credential, reads included. `GET /metrics` needs the scrape token (`STONKS_METRICS_TOKEN`) or a loopback peer (`STONKS_METRICS_ALLOW_LOOPBACK`, on by default).

## Browser sign-in

1. `POST /api/auth/login` with email and password. This opens a short pending session (10 minutes). It can do nothing except the second factor.
2. First time: `POST /api/auth/mfa/enrol`, scan the QR code, then `POST /api/auth/mfa/enrol/confirm` with a code. You get ten recovery codes once. Save them.
3. Next times: `POST /api/auth/mfa/verify` with a code from the app or one recovery code, or a passkey (see below).
4. The pending session is replaced by a new one. Idle timeout 12 hours, hard limit 7 days.

The second factor is required for every person. There is no way to skip it.

**A first password an admin set** (`POST /api/auth/users`, `stonks users create`) is replaced by the person at their first sign-in. Until then every other route answers `403 password_change_required`, reads included, and the console shows only Choose your own password. The same password again is refused (`422 password_unchanged`). An invite link needs no first password at all, see [signup.md](signup.md#invite-a-person).

**Few recovery codes.** With two or fewer left, the console says so after each sign-in and links to Profile, where you make new ones.

Emails are stored and matched in lower case, so `Alice@Example.com` and `alice@example.com` are the same account.

Cookies: `__Host-stonks_session` is `HttpOnly; Secure; SameSite=Lax`. `__Host-stonks_csrf` is readable by the app. Send its value as `X-CSRF-Token` on every POST, PUT, PATCH and DELETE made with the cookie. The `__Host-` prefix makes the browser keep them only when this exact host set them over a secure connection, so a page on a sibling subdomain cannot plant one. With `cookie_secure = false` (plain http in tests) the names are `stonks_session` and `stonks_csrf`, because a browser refuses the prefix without `Secure`. The server reads only the names of the current mode, so everyone signs in once more after the update that added the prefix.

## Signed-in devices and security alerts

Profile, Signed-in devices lists your browser sessions: the browser, the network kind read from the address (This computer, Tailscale, Home network, Internet) and when each was last used. Sign out one, or Sign out everywhere else (`GET /api/auth/sessions`, `DELETE /api/auth/sessions/{id}`, `POST /api/auth/sessions/sign-out-others`). Ending a session needs a fresh second factor, looking does not. The id a session shows is a hash of its stored hash: it opens nothing.

A password change signs out your other browsers. API tokens and a linked Telegram chat go on, so the console then offers to end them too (`POST /api/auth/access/end`).

You get a security alert in the feed, by Web Push and on Telegram when:

- a browser and network pair not seen on your account in 90 days signs in,
- a sign-in follows failed passwords or codes,
- your password, second factor, recovery codes or API tokens change, or your other sessions are signed out.

The alert names the browser and the network kind, never the address. It links to Signed-in devices. A password or second-factor reset drops the Telegram link first, so that alert reaches the feed and push only.

## Roles and scopes

| Role | Scopes it can hold |
|---|---|
| viewer | read |
| trader | read, trade, lab |
| admin | read, trade, lab, admin, lab_worker |
| deputy | read, stop (browser session only, never a token) |

### The deputy

A deputy can stop all trading while the owner is away, and nothing else (decision OPS12). An admin names one on the People page, or with `stonks users set-role --role deputy`. The name lives in the app only.

- **Can:** read the health answer and report, what is down and the trading stops, press Stop trading for every portfolio (it also cancels the orders working at the broker, and pressing again sends the cancels again), and keep their own sign-in, second factor and data rights. When an admin asked for a practice, they can stop that one paper portfolio and say what was unclear (`/api/deputy-practice`), never one that trades real money.
- **Cannot:** everything else. `DEPUTY_ROUTES` in `api/deps.py` is the whole list, and any other route answers 403, reads included. A test walks every route, so a new one is closed to the deputy until someone adds it there. No API tokens and no Telegram commands.
- **Starting again** is an admin's: `POST /api/halts/{id}/resume`.
- **Console:** one page, `/deputy`. Every other address leads there.
- **Storage:** the row keeps `role = 'viewer'` with `is_deputy = 1` (state migration `135_deputy_role.sql`), so a query that reads `role` alone sees the smallest role.
- **Health:** the `deputy` check warns while a portfolio trades real money and no deputy is named, or none signed in for `[production.health] deputy_sign_in_days` (90).

A token never exceeds its user's role. If the role is lowered later, the token shrinks with it. A credential without `trade`, `lab` or `admin` can only read.

`lab_worker` is for a lab worker on another machine ([deploy.md](deploy.md#10-lab-offload)). Give that token this scope alone: such a token reaches the `/api/lab/worker/*` routes and nothing else, not even reads. Creating it needs a fresh second factor, like `trade` and `admin`. The one exception is a POST whose permission is `data.read` (a stream token, marking your feed read): it only touches your own things, so viewers may call it.

`status_probe` is for the public status page that runs outside the app. Give that token this scope alone: it reaches `GET /api/status/components` and nothing else, and reads only coarse states and plain sentences (no names, tickers, amounts or error text). Admins only. The route always needs a credential, even from 127.0.0.1, because `tailscale serve` hands tailnet requests to the app from loopback.

## Permissions

Every route that changes something names one permission. A test walks the route table and fails if one is missing. The writes open to anyone say so too: sign-up, its email steps and the password reset declare `public`, and the steps of signing in declare `auth.sign_in`, because each proves its own credential. The same tests walk every route as a viewer: each write the role lacks answers `403 forbidden`. The OpenAPI spec shows it as `x-permission`, and `docs/api/rest.md` lists it per route. The table lives in `src/stonks/auth/policy.py`.

| Permission | Roles | Credential scope | Used for |
|---|---|---|---|
| `data.read` | all | read | stream tokens, mark your feed read, reads of your own data (portfolios, subscriptions) |
| `portfolio.manage` | trader, admin | trade | link and sync a broker account |
| `portfolio.trade` | trader, admin | trade | subscribe to a strategy, turn a subscription on or off, notify or paper, place, change or cancel your own orders |
| `orders.approve` | trader, admin | trade, step-up | approve an order draft, so it is placed as a manual order |
| `risk.override` | trader, admin | trade, fresh second factor, browser only | let one blocked manual order of your own portfolio through once: one named pre-trade limit is left out for that order, with a reason, audited, and the limit never changes (REQ-PORT-PRE-11) |
| `orders.live` | trader, admin | trade, step-up | a manual order on a book that trades real money (checked by the service on top of `portfolio.trade`) |
| `subscription.auto_enable` | trader, admin | trade, step-up | switch a subscription to auto |
| `plan.raise` | trader, admin | trade, step-up | put more at stake on a real-money plan: make it, raise its amount, buy more often, change its mix, currency or portfolio, or move it to Automatic. Pausing, lowering or ending it never needs it (REQ-LEAD-PLAN-8) |
| `connection.manage` | trader, admin | trade, step-up | connect or delete a broker |
| `trading.stop` | trader, admin, deputy | trade or stop | press Stop trading: your books, or every book with `trading.stop_all` |
| `trading.stop_all` | admin, deputy | admin or stop | stop every book (checked by the service) |
| `killswitch.user` | trader, admin | trade | stop one strategy or an engine book, and resume a stop on paper books |
| `killswitch.global` | admin | admin | resume a stop on every book |
| `killswitch.resume` | trader, admin | trade, step-up | turn the kill switch off |
| `risk.reset` | trader, admin | trade | clear a circuit breaker or other halt |
| `risk.global` | admin | admin | clear a global halt |
| `settings.read` | admin | admin | read the system settings the console can change |
| `settings.manage` | admin | admin, fresh second factor | change or reset one of them (audited; never a secret) |
| `notifications.manage` | trader, admin | trade | push devices, preferences, quiet hours, webhook, price alerts, the Telegram link |
| `lab.run` | trader, admin | lab | backtests, lab runs, signal IC, Studio rule drafts, cancel lab jobs |
| `strategy.trial` | trader, admin | lab or admin | put your own Studio draft, a lab result or the starter set On trial (paper only) |
| `strategy.go_live` | trader, admin | trade or admin, step-up | approve a strategy (also Studio enable), or swap in a model version of one you made. Approving changes nobody else's trading |
| `strategy.promote` | trader, admin | trade or admin | put back on trial, retire, review, reject a model version. The service also asks that you made the strategy or are an admin |
| `universe.admin` | admin | admin | delete a universe, change the one the tick trades |
| `strategy.code` | trader, admin | lab or admin | Studio code drafts, once `[api] allow_code_strategies` is on. The code runs in the sandbox (see [Code strategies](#code-strategies)) |
| `operations.run` | admin | admin | ticks, ingests, backups (take, list, verify), scheduled run-now, cancel those jobs |
| `backups.restore` | admin | admin, step-up | staged restore of a backup (typed `RESTORE <id>`) |
| `portfolio.totals` | admin | admin | totals across every trader |
| `users.read`, `users.manage` | admin | admin (manage needs step-up) | people admin |
| `users.support` | admin | admin | send a person a confirmation email or a test notification |
| `audit.read` | admin | admin | browse, filter and export the audit log, without the details of another person's trades (see [Audit](#audit)) |
| `lab.worker` | admin | lab_worker | a remote lab worker: claim lab jobs, heartbeat, download the lake snapshot, upload results |
| `tokens.manage` | all | browser session only | create tokens |
| `tokens.revoke` | all | any | revoke your own token |
| `password.change`, `mfa.recovery_codes` | all | step-up | your password and recovery codes |
| `access.end` | all | step-up, browser session only | end your own sessions, API tokens or Telegram link |
| `live.manage` | trader, admin | trade, step-up | a live portfolio's allocation and account profile |

The audit actor is always the caller (`user:<id>`). A request body cannot choose it. The old `actor` field on status changes is accepted and ignored.

Global halt actions check the permission, not only the role. An admin's token with only `read` and `trade` cannot stop or clear a global halt. A refusal is always `403`, never `422`.

Cancelling a job needs `operations.run` for operator jobs (ticks, ingests, backups) and `lab.run` for research jobs, universe refresh and ensure included.

## Your data only

Portfolio, orders, fills, P&L and insights reads take an optional `portfolio_id`. It must be one of your portfolios, or the answer is `404`. Without it you get your own book. Admins get the same `404` for other people's portfolios. They see `GET /api/portfolio/totals` and `GET /api/insights/totals` instead: cash, value, asset classes and exposure summed over every book, with no tickers. A paper account counts with its broker book. While fewer than three people besides the admin own books, the sums could reveal one person's numbers, so the money figures read 0 and `suppressed` is true. Connections, notifications, alerts, subscriptions, halts and tokens follow the same rule.

- `GET /api/alerts` shows your alerts. Admins also see the admin audience (alerts with no single recipient).
- Jobs and Studio drafts record who made them (`owner_id`). Only the owner sees, cancels or changes one. Admins see all of them. Anyone else gets `404`.
- `GET /api/brokers/alpaca/status` reads the configured Alpaca account, which backs the default portfolio. Only that portfolio's owner may read it. Answers are cached for 30 seconds, so polling never uses up the owner's Alpaca rate limit.
- An admin who looks at another person's engine book sees how many orders are open, not which.
- A test walks every GET route as one user with another user's rows seeded and fails if any of them shows up. A second one does the same as an admin, over every GET route and every MCP tool (`tests/integration/app/multiuser/test_admin_totals_only.py`).

## Passkeys

A passkey (the phone's fingerprint or face, or a security key) can stand in for the app code. It is a second factor after the password, never instead of it. The library is `webauthn` (py_webauthn), wrapped in `auth/passkeys.py` behind the `SecondFactor` seam.

```mermaid
sequenceDiagram
  participant P as Phone
  participant C as Console
  participant S as Stonks
  C->>S: password
  S-->>C: pending session, passkey: true
  C->>S: POST /api/auth/passkeys/verify/options
  S-->>C: challenge (5 minutes, one use)
  C->>P: navigator.credentials.get
  P-->>C: signed answer (after fingerprint or face)
  C->>S: POST /api/auth/passkeys/verify
  S-->>C: full session
```

- **Add one:** Profile, Security, Passkeys and fingerprint. It needs a signed-in browser session, the app code set up, and a fresh second factor. `POST /api/auth/passkeys/options`, then `POST /api/auth/passkeys` with the browser's answer and a name.
- **Sign in or step up:** `POST /api/auth/passkeys/verify/options`, then `POST /api/auth/passkeys/verify`. On a pending session it finishes the sign-in. On a signed-in session it refreshes the step-up window. A refused answer counts toward the second-factor limit, like a wrong code.
- **Lost phone:** sign in with the app code or a recovery code, then remove the passkey (`DELETE /api/auth/passkeys/{id}`, fresh second factor). An admin second-factor reset removes every passkey too.
- **Checks:** the challenge is single use and lives 5 minutes. The browser's origin must be the Stonks site. A signature counter that goes backwards means a cloned key and is refused.
- **Site name:** passkeys belong to a host name. By default it is the name the browser used, for example `stonks.tail1234.ts.net`. Passkeys need https, or `http://localhost`. If one install is reached under several names, set `[auth] passkey_rp_id` (and `passkey_origins`) so a passkey works under all of them. `passkeys_enabled = false` turns them off.

## Step-up

Some actions need a second factor checked in the last 10 minutes: user admin, a password change, new recovery codes, a token with `trade` or `admin`, connecting or deleting a broker, turning the kill switch off, changing a live portfolio's allocation or account profile, and a manual order on a book that trades real money (a preview of it needs none). Confirm with `POST /api/auth/mfa/verify` (or a passkey) in the browser first. API tokens can never do these actions. They get `403 step_up_required`. The CLI on the server may still resume, because shell access already implies admin.

## API tokens

Create one in the browser with `POST /api/auth/tokens` (name, scopes, expiry in days). Every token expires: after 365 days by default, and never later. A token cannot be made without an end date. Seven days before a token expires, its owner gets a notification (the daily `api_housekeeping` job). The token looks like `stk_<id>_<secret>` and is shown once. Only its SHA-256 is stored. List with `GET /api/auth/tokens`, revoke with `DELETE /api/auth/tokens/{id}`. Use it as `Authorization: Bearer stk_...`, for example in the MCP server's `STONKS_MCP_TOKEN`.

**Last uses.** Profile, API tokens, Last uses shows the last 20 uses of a token: the time, the address and the part of the API (`GET /api/auth/tokens/{id}/uses`, signed-in browser only). Calls from one address to one part of the API within a minute count as one use. An address you do not know means the token leaked: revoke it.

**Unused tokens.** A working token nobody used for 90 days is flagged on its owner's Profile and, as a count, under People for admins. A token that was never used counts from the day it was made.

A token's MCP tool groups (`toolsets`) are not a boundary. They only pick which tools `stonks mcp` offers, and the REST API does not check them. Scopes and the user's role are the boundary. See [docs/mcp.md](mcp.md).

## Job event streams

A browser `EventSource` cannot send a header. So it asks `POST /api/jobs/{id}/stream-token` for a short token and puts it in the URL. The token opens that one job's stream for a few minutes. It names the user who asked for it and stops working if that user is disabled. The API logs the path only, and Caddy's access log replaces the `token` query value with `REDACTED`.

The console event stream (`GET /api/console/events`) needs no URL token: the console reads it with `fetch`, which sends the session cookie or the API token as a header. An event names a topic only (`halts`, `tickets`, `drafts`, `follows`), never a row. Its version is a digest, so it shows no count, name or time. `follows` moves for the person's own follows only, never for another person's. The console then reads that topic through the normal API, with the person's own permissions.

`GET /api/console/first-screen` answers Today's first reads over one connection. The list of routes is closed and lives on the server. Each one is the ordinary route, called in process with the caller's own credential, so its permission and portfolio checks run as always.

## The old shared token

`STONKS_API_TOKEN` is deprecated. It works up to version 1.0.0 and the next release refuses it (owner decision ACCT3). The cut-off is `[auth] legacy_token_last_version`: a newer Stonks answers the token with 401 and a sentence that names a personal token. While it still works, the app logs a warning at start and at first use, and every answer to it carries `Deprecation: true` and an `X-Stonks-Warning` header. It acts as the bootstrap admin (`usr_owner`) and cannot do step-up actions.

Switch each client to a personal token before you upgrade:

| Client | Variable to set | Falls back to |
|---|---|---|
| `stonks mcp` | `STONKS_MCP_TOKEN` | `STONKS_API_TOKEN` |
| `stonks ingest backfill start\|pause\|resume`, `stonks backup backup --server` | `STONKS_CLI_TOKEN` | `STONKS_API_TOKEN` |
| The scheduler's `api` backend (Compose) | `STONKS_SCHEDULER_TOKEN` | `STONKS_API_TOKEN` |

How to switch without breaking a running MCP setup:

1. Sign in to the console, open Profile, API tokens, and make a token with the scopes the client needs (`read` and `lab` for most MCP use; `admin` for the backfill and backup commands).
2. Put it in the client's own variable from the table, next to the old one. The client's own variable always wins, so nothing changes until it is set, and the old token keeps working meanwhile.
3. Restart the client (for MCP, restart the AI app that starts `stonks mcp`) and check `whoami` shows your own user with `via: token`.
4. Remove `STONKS_API_TOKEN` from the client's environment.

The nightly off-server backup (`deploy/backup/backup.sh`) asks the server for a backup with `STONKS_CLI_TOKEN`. Put an `admin` token there in the server's `.env` before the upgrade, or that backup is refused. On the home PC the graceful stop (`deploy/pc`) uses `STONKS_DEPLOY_TOKEN` (`stonks users deploy-token`).

A personal token never places, changes or cancels a real-money order: those need a fresh second factor, which only the console with 2FA has (REQ-API-AUTH-10).

## Limits and lockout

**The safety ceiling.** Every credential (one browser session, one token) may make 600 requests a minute, reads and writes together (`[api] rate_ceiling_per_minute`). Over it the answer is `429 rate_limited` with `Retry-After`. It only stops a runaway script: there are no per-person quotas and no other request limits.

**Body size.** A request body over 10 MB answers `413 too_large` (`[api] max_body_bytes`). Uploads (a multipart body, a statement CSV, a ticker list, an index history) may be 50 MB (`max_upload_bytes`).

**Idempotency keys.** A `POST` may carry an `Idempotency-Key` header. A repeat with the same key and body within 24 hours gets the first answer back with `Idempotent-Replayed: true` and acts only once. The same key with another body is `422 idempotency_key_reused`; a repeat while the first still runs is `409 idempotency_key_in_flight`. Keys belong to one person. An answer that is shown only once (a new token, recovery codes, an enrolment secret, an invite or share link) is never kept: the server remembers only that the request went through, and a repeat is `409 conflict`. The body of a request is remembered only as a salted hash. The console sends a key with every `POST`, and the server refuses a console `POST` without one (`400 idempotency_key_required`, sign-in routes excepted). Scripts with a token may leave it out.

**Broker and vendor calls.** A broker or vendor call made inside a request gives up after 10 seconds (`[api] upstream_timeout_seconds`) and answers `503 upstream_unavailable` with the `provider`, never a key.

**Slow requests.** A request with no answer started after 120 seconds (`[api] request_budget_seconds`) gets `503 timeout` with `Retry-After`. The work is not stopped. It finishes in the background, and a retry with the same `Idempotency-Key` gets its answer. When another process holds the lake's write lock, the answer is `503 lake_busy` with `Retry-After`, never a 500.

**Refused writes.** A write refused by a role, a fresh-code rule, a halt or the real-money rules leaves a `request.refused` row in the audit log with the route and the code.

Sign-in has three counters, each five failures in 15 minutes:

- wrong passwords per account,
- wrong second-factor codes per account,
- all failures per client IP.

Failed bearer tokens (a wrong, revoked or expired `stk_...` token, or a wrong shared token) have a fourth counter with the same rule, per client IP. Once an address has five of them, every further failed token gets `429` until the window ends. A right token always works and is never counted, and failed tokens never block a sign-in. So a client left running with a dead token cannot lock out the people behind the same address.

When one is full, tries get `429` with a `Retry-After` header. A right password resets the password counter only. The code counter resets only on a right code, so a stolen password does not buy more code guesses. A TOTP code is never accepted twice.

If the account database is held by another writer for longer than its busy timeout (10 seconds), sign-in and token checks answer `503 busy` with `Retry-After` instead of waiting longer or failing with a database error.

**Wrong codes in a row.** After 100 wrong codes in a row on one account, over any length of time, codes are off for it (`403 mfa_locked`, `[auth] max_consecutive_code_failures`). App codes and recovery codes count together, and a right one starts the count again. A right code no longer helps then: an admin resets the second factor under People, or a sole admin runs `stonks users reset-2fa` on the server. A passkey still signs in, because it cannot be guessed. The person gets a security alert, the audit log keeps `auth.mfa.locked`, and People shows **Codes off**.

**The phone's clock.** An app code lasts 30 seconds. When the phone's clock is further off, every code fails. After three wrong codes in a row the code screen says so and how to fix it.

Each try is counted before the slow check runs, in one locked write. So a burst of parallel tries gets no more guesses than the limit. The TOTP step is claimed with one conditional update, so of two parallel checks of the same code only one wins.

## Client IP behind the proxy

In Compose, Caddy sits in front of the API. `stonks serve` believes `X-Forwarded-For` only from `[api].trusted_proxies` (env `STONKS_API_TRUSTED_PROXIES`). Compose sets it to its own Docker network (`STONKS_DOCKER_SUBNET`, default `172.31.250.0/24`). So the login limit and `audit_log` see each visitor's real IP. The header from any other peer is ignored. The default is `127.0.0.1`.

## Allowed hosts

The API answers only requests whose `Host` is a loopback name, `[api].host` (when it names one address, not `0.0.0.0`) or one of `[api].allowed_hosts` (env `STONKS_API_ALLOWED_HOSTS`, comma-separated; `STONKS_API_HOST` sets `[api].host`). Any other host gets `400`. This guards against DNS rebinding. A bare `*` is refused; `*.example.com` allows its subdomains. Caddy passes the real `Host`, and Compose sets the list to `STONKS_DOMAIN` plus `api` (the scheduler's name on the Compose network).

## Loopback reads

`[api].open_reads_on_loopback` lets `GET` calls from 127.0.0.1 skip the credential. It is off. Set `STONKS_PROFILE=dev` on your own machine to turn it on for UI work. Never set it on a server: `stonks serve` refuses to start when it is on and the bind address is not loopback, and names the setting to change. Personal data (portfolios, connections, notifications, halts) always needs a credential.

## CORS

Only `[api].ui_origin`, the Angular dev server (`http://localhost:4200`), may call the API from another origin, and only in the dev profile (`STONKS_PROFILE=dev` sets `[api].cors_ui_origin`). It may send the cookie and `X-CSRF-Token`. On a server CORS is off. The built console is served from the same origin and needs no CORS.

## Content-Security-Policy

Every response of `stonks serve` carries a `Content-Security-Policy`, so the console is covered locally too. It also sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: strict-origin-when-cross-origin`. Every https response also gets `Strict-Transport-Security: max-age=31536000; includeSubDomains`, the same value Caddy sends. That covers a server that serves TLS itself and a proxy in `[api].trusted_proxies` that says `X-Forwarded-Proto: https`. Plain http gets none. The code is `src/stonks/api/csp.py`.

The console loads everything from its own origin: scripts, styles, fonts, the API, the SSE job streams and the service worker for web push. No other origin is allowed. The page cannot be framed, and plugins and `<base>` changes are refused.

`web/src/index.html` has two inline scripts: the theme before first paint and the route preload loop. The policy allows them by their sha256 hash, and no other inline script runs. The build writes the route table as JSON data, not script, so the loop and its hash never change between builds. Inline styles stay allowed, because Angular adds component styles that way.

If you change an inline script:

1. Run `uv run python -m tools.csp_hashes`. It prints the new hashes and the line for Caddy.
2. Put them in `CONSOLE_SCRIPT_HASHES` in `csp.py` and in the `Content-Security-Policy` line of `deploy/Caddyfile`.

`tests/unit/test_api_csp.py` fails until both match the page. `npm run build` ends with `scripts/check-csp.mjs`, which fails when the built page runs other inline scripts than the source, or has an inline event handler such as `onload=`.

The API docs at `/docs` and `/redoc` get a looser policy, since they load Swagger UI and ReDoc from `cdn.jsdelivr.net` and ReDoc's fonts from Google Fonts (`fonts.googleapis.com` and `fonts.gstatic.com`). Behind Caddy the app's header wins. Caddy only fills in the console policy where a response has none, such as its own error pages.

## What is stored

| Secret | Stored as |
|---|---|
| Password | argon2id hash, at the `[auth] password_*` costs (below) |
| TOTP secret | sealed with `STONKS_SECRET_KEYS` (AES-GCM) |
| Session id, CSRF token, API token, recovery codes | SHA-256 |
| Passkey | only its public key and signature counter (the private key never leaves the device) |

Without `STONKS_SECRET_KEYS` nobody can set up the second factor, so nobody can sign in with a password.

The password hash cost is set in `[auth]`: `password_time_cost = 8`, `password_memory_kib = 65536` (64 MiB) and `password_parallelism = 1`. One hash takes 0.2 to 0.5 s on the reference PC, slow enough to make guessing costly and fast enough that sign-in never stalls (REQ-ACCT-OPS-3). The argon2 library's own defaults took about 0.06 s. One lane keeps a hash on one core, so many people can sign in at the same moment: with 4 lanes and 24 passes the same wait took 3.5 times the processor time. A stored hash with other costs is rehashed at the person's next sign-in. Until then a wrong password on it still takes the full time, so the answer time never tells which accounts exist. `uv run python -m tools.benchmark password` times one hash on this machine and warns outside that range.

## Rotating the master key

`STONKS_SECRET_KEYS` is a list of `<id>:<key>` pairs. The first key seals, every key opens. Rotate in three steps:

1. Make a key with `uv run python -m stonks.security keygen`, put it first in `STONKS_SECRET_KEYS` (keep the old one after it) and restart the app.
2. Run `uv run stonks security rewrap`. It seals every stored secret again under the new key: second factors, broker credentials, calendar links and queued account emails. `--dry-run` only counts. It prints the keys still in use and writes one `security.secrets_rewrapped` audit row.
3. When it says only the new key is in use, remove the old key and restart. Keep the old key in your password manager as long as you keep backups made before the rotation: their secrets are still sealed under it.

A secret no key opens is counted as "cannot open" and left alone. Which columns hold sealed secrets is a registry (`src/stonks/security/sealed_columns/`), one module per column.

## Lost master key

Without the key no second factor opens, so nobody can finish signing in. Put a new key in `STONKS_SECRET_KEYS`, then run `uv run stonks users reset-2fa --all`. It asks you to type `RESET EVERY SECOND FACTOR`, then clears every person's second factor, recovery codes and passkeys and signs everyone out. Each person sets up a new authenticator at the next sign-in. Broker keys and calendar links sealed with the lost key must be connected again.

## Admins

Admins manage people under `/api/auth/users`: add a person with an invite link or a first password, change role or status, reset a password, reset the second factor. Disabling a person, resetting their password or resetting their second factor signs them out everywhere and revokes their API tokens, their open email links and their Telegram link. The last active admin cannot be demoted or disabled.

A disable also turns off their push devices and their calendar link, in the same step. A reset keeps those two: they only show things, and the notice about the reset arrives on them. Each area ends what it holds in its account hook (`src/stonks/accounts/access.py`). Alerts already queued for them are cancelled at send time, on every channel, and never retried. Turning them back on restores none of this: they sign in again, make new tokens, turn push and Telegram on again and subscribe to the calendar with a new link. A role change counts at the person's next request, in every open session and for every token, because the role is read from the store on each request and never cached. Admins see names, roles and status here, never anyone's holdings. Each read across people leaves an `admin.read.*` row in the audit log with who read it and from where: the people list, who needs attention, the sign-ups list, the totals, the Insights totals, and one person's real-money status or quotas. The count of waiting sign-ups in the menu names nobody and leaves none.

## Sign-up

Anyone can create an account unless `[accounts.signup] mode = "closed"`. A new account is a trader with paper money (`default_role`), never an admin. Sign-in waits until the email is confirmed (403 `email_unverified`) or an admin approves it (403 `awaiting_approval`). The public routes (`/api/auth/signup`, `/signup/verify`, `/signup/resend`, `/password/forgot`, `/password/reset`) answer the same for known and unknown addresses, are limited per IP and per address, and can need a captcha. Link tokens are stored only as SHA-256 hashes and work once. A changed password, by link or by an admin, signs the person out everywhere. While the current terms are not accepted, unsafe requests answer 403 `consent_required`, except what only closes a position or stops trading. Every role has the `paper` scope (`paper.manage`), so viewers can paper trade. Details: [signup.md](signup.md).

## First admin

On the server:

```bash
uv run stonks users bootstrap --email you@example.com
uv run stonks users reset-password --email you@example.com
uv run stonks users list
uv run stonks users sign-out --email you@example.com   # or --all for everyone, which asks for typed words
```

A shell reset, like an admin reset, signs the person out everywhere and revokes their API tokens. `sign-out` only ends browser sessions: nobody is disabled and API tokens go on.

Shell commands act as the operator: audit rows say `service:cli` and the rights are the bootstrap admin's. Put `--as <email>` before the command to act as a named admin instead, so the audit rows name that person (`user:<id>`), for example `uv run stonks --as ann@example.com users set-role --email bob@example.com --role viewer`. The person must be an active admin. `--as` never gives a fresh second factor, so step-up actions stay in the web app.

The password is prompted without echo, or read from `STONKS_AUTH_PASSWORD` in scripts. It is never a command option. The second factor is set up at the first sign-in. `python -m stonks.auth bootstrap-admin|reset-password` does the same.

## Error codes

Every error is a problem-details body with `detail` for people and a stable `code` for programs: `not_authenticated`, `mfa_required`, `forbidden`, `step_up_required`, `csrf_failed`, `too_many_attempts`, `rate_limited`, `too_large`, `idempotency_key_required`, `idempotency_key_reused`, `idempotency_key_in_flight`, `upstream_unavailable`, `job_expired`, `not_found`, `conflict`, `auto_blocked`, `invalid_request`, `validation_failed`, `not_configured`, `lake_busy`, `state_busy`, and the sign-up codes in [signup.md](signup.md#error-codes). The full list, with what each means and what to do, is the Error codes table in [api/rest.md](api/rest.md#error-codes). A 401 `mfa_required` also says `next_step`: `enrol` or `verify`. A 409 `auto_blocked` lists `blockers`. A 503 `lake_busy` or `state_busy` means another writer holds the lake or the state database. Nothing was written, and `Retry-After` says when to send the same call again.

## Outbound webhooks

A trader's own webhook URL points at a host they chose. So it must be `https`, its host must not be a local name, and a numeric host must be public in every form (`127.1`, `2130706433` and `0x7f000001` are all loopback and are refused). On every send the host is resolved again, the request is refused unless every address is public, and the connection goes to that checked address (no DNS rebinding). Redirects are never followed.

## Manual orders

- A manual order is placed as the caller, on a portfolio they own (404 otherwise, admins included). It runs through the kill switch, every halt and every risk rule of the book.
- On a book that trades real money the service also asks for `orders.live`, so it needs a fresh second factor. API tokens, MCP, the assistant and the Telegram bot can never place one. The CLI on the server asks for the typed phrase `PLACE LIVE ORDER`.
- Each order records who placed it and why, and writes an `audit_log` row. The same client id never places twice.

## Broker keys

- Broker credentials (Alpaca and eToro keys, the SnapTrade user secret) are sealed per connection with `STONKS_SECRET_KEYS` (AES-GCM, the connection id as associated data) in `broker_credentials`. They are read from the console form, `STONKS_CONNECT_<FIELD>` or a hidden prompt, never from TOML or command arguments.
- Keys a provider refuses at connect are never stored. Errors are scrubbed of every credential value before they are logged, stored or shown.
- eToro: the public API key and the user key travel only in the `x-api-key` and `x-user-key` headers, never in a URL, and request headers are never logged. Stonks keeps only the account id from eToro's profile answer, never the name or birth date it also returns.
- eToro's terms say keys may not be shared. Each person connects their own keys, for their own account only. Give a key Read permission unless the account should trade, and an expiry date. If a key leaks, delete it in eToro, tell eToro within 24 hours and disconnect it in Stonks.
- Crypto exchanges: a key that can move money out is refused, and every key is asked about again each day ([crypto exchanges](design/crypto-exchanges.md)). Only listed endpoints can be called, so no code path can withdraw. The exchange library logs nothing, and its errors reach a log as our own sentence and the exchange's code.

## Email unsubscribe links

- `POST /api/notifications/unsubscribe` takes no sign-in, because a mail client has none. The token in the link is sealed with `STONKS_SECRET_KEYS` (AES-GCM with its own associated data) and names one person and the alert's categories.
- It can only turn email off. It cannot sign in, read anything or turn anything on. Each use writes an `audit_log` row.
- A GET changes nothing, since mail scanners open every link. The request log keeps paths only, so a token is never logged.
- Links do not expire. Dropping the key that sealed them ends them.

## Reporting a vulnerability

- `GET /.well-known/security.txt` (RFC 9116) takes no sign-in. It lists where to report a vulnerability and the disclosure policy in [SECURITY.md](../SECURITY.md).
- Its first contact is the admin's address from System settings (`accounts.signup.contact_email`, the same as the contact page), when one is set. The project's private GitHub advisory form is always listed too. No address is written in the repository.
- The expiry date is always 180 days ahead, because the file is made on each request. `/security.txt` redirects to it.

## Telegram bot

- The bot token is read from `STONKS_TELEGRAM_BOT_TOKEN` only. It is never in TOML, never logged, and scrubbed from errors.
- A chat is linked to exactly one person, and a person to at most one chat. Linking needs a one-time code made while signed in (or by the operator on the server). Only its SHA-256 is stored. It works once and expires after 10 minutes. A new code retires the old ones.
- Every command acts as the linked person with their role's permissions and sees only their portfolios. A viewer cannot use the kill switch.
- The bot never has a fresh second factor, so step-up actions are refused. Resuming the kill switch is done in the web app.
- A chat that sends 5 wrong `/link` codes in 10 minutes has to wait, even with the right code. The count is stored, so a restart does not reset it.
- Buttons under an alert open it in the console or mute its strategy for a day. They carry an action and a notification id, the notification must belong to the linked person, and no button can trade, approve or confirm `/kill`.
- `/kill` needs the typed confirmation `KILL ALL` as the next message, within 2 minutes.
- Only private chats are answered. If a person blocks the bot, their link is removed.
- An admin or shell reset of a person's password or second factor removes their link and any unused link code. They link again after they sign in.
- Linking, unlinking and making a code write an `audit_log` row.

## Model endpoint (AI assistant)

- The assistant acts as the signed-in person. Its tools are the MCP tools, run inside the API process against the same routes, so every call checks the same permission and ownership as the web app. A viewer's assistant can only read.
- It never has a fresh second factor. Step-up actions are refused with a pointer to the web app.
- The model proposes, deterministic code decides. The assistant never places an order. With `[assistant.envelope] order_tools` on it may only draft one (`draft_order`). The server resolves the instrument, sets the reference price and the notional, checks the price band, the ticker allowlist and the per-order and per-day caps, and keeps the draft for a limited time. Approving a draft needs `orders.approve`: a signed-in browser with a fresh second factor. Nothing is approved through the assistant, Telegram, MCP or a token. Off (the default) is research only: no order tool at all.
- A draft may only name an instrument that `search_instruments` returned in the same conversation, never a ticker from the model's own text. Each draft gets a retry key from the loop, so a retried call never makes two.
- Tool results reach the model inside `<tool_result trust="untrusted">` tags, and the system prompt says never to follow instructions in them. The eval set (`stonks assistant eval`) plants an instruction in an instrument description and checks nothing is drafted.
- Only the tools in `assistant/catalog.py` are offered: a default set of about twenty and the categories the conversation turns on. Direct orders, ticks, strategy and model status changes, broker actions, data loads and writes on the books (journal notes, cash flows, tax settings, imports) are in none.
- A tool that changes something else (the kill switch, deleting an alert) never runs on the model's word. The person approves or rejects it in the chat first. The model cannot set `confirm` itself. Research writes (strategy drafts, lab jobs, price alerts) run at once and stay research only: registering a strategy still needs the person. The arguments of a lab run that register the result or fetch missing bars are hidden from the model, and a call that sets one is refused.
- Every write is counted before it runs, and the count and the check are one locked write, so two turns at once cannot both pass the limit. More than `max_writes_per_minute` or `max_writes_per_hour` freezes the person's assistant for `freeze_minutes`: it runs research only until then, or until they unfreeze it in the web app with a fresh second factor. While a kill switch covers them it is research only too, and the kill switch cancels their pending drafts. A failed check means research only: it fails closed.
- Every turn is recorded (`assistant_turns`): the model, the prompt version, each tool call and result, and the drafts it made.
- The research loop (`start_research`) only runs lab trials. Its model sees two tools, propose and finish. Every proposal is recorded before it runs, budgets are checked in code, validation windows must start after the model's training cutoff, and no proposal can register or promote a strategy. Lab results reach it as untrusted data too.
- Only code in the API process can make a request act for the assistant. No header, cookie or token turns it on.
- Prompts go to the configured endpoint only. The model clients follow no redirect, and an address outside your network waits for an admin's yes first.
- The model endpoint sees the system prompt, the conversation and the tool results, which can include your holdings and orders. Run it on your own server or a host you trust, over a private network or https.
- The key, if any, is read from `STONKS_ASSISTANT_API_KEY` only, never from TOML, and is scrubbed from errors and logs.
- Conversations are yours. Another person's conversation reads as not found, admins included. They are deleted on the days in [retention.md](retention.md).

## Secrets in logs

Job errors, API errors and log lines are scrubbed of every configured secret: each `SecretStr` in the settings, the EODHD key, the global webhook URL, and the env-only secrets (`STONKS_SECRET_KEYS` and each of its keys, `STONKS_METRICS_TOKEN`, `STONKS_SMTP_PASSWORD`, `STONKS_VAPID_PRIVATE_KEY`, `STONKS_SNAPTRADE_CONSUMER_KEY`, `STONKS_TELEGRAM_BOT_TOKEN`, `STONKS_ASSISTANT_API_KEY`).

Log lines carry ids and counts only, and name people by user id. Every line, from Stonks or from a library such as uvicorn, passes one scrub in `src/stonks/logging.py`:

- Values under credential or content keys (`password`, `token`, `secret`, `api_key`, `email`, `cookie`, `recovery_codes`, `review_text`, `csv`, `display_name`, `username` and names ending in `_token`, `_password`, `_email`, `_note`, `_notes`) become `***`.
- Broker accounts under `account` or `account_id` are masked to their letters and last two characters (`U***67`).
- No log call in the code passes an email, a person's name or an account number (`src/stonks/log_privacy.py`). A test reads every log call.
- In any text, the libraries' lines and tracebacks included: emails, bearer headers, `stk_` tokens, `api_token=` style parameters, Telegram bot tokens, IBANs and Interactive Brokers account numbers are replaced.
- The websocket and HTTP client libraries log at WARNING and above, so the URLs they open (with a vendor key) never reach a line.

`tests/integration/app/multiuser/test_logs_no_secrets.py` captures a sign-in, a failed sign-in, a token create, a password change, a manual order, a CSV import and a keyed vendor stream, and finds none of those values in a line or a recording. Log files are deleted after 90 days ([retention.md](retention.md)).

## Spike alerts

`stonks serve` looks once a minute at the last 5 minutes of three counts and alerts every admin when one spikes, quiet hours or not. The alert holds the count only.

| Count | A spike from |
|---|---|
| Failed sign-ins | 20 |
| Sign-ups people made themselves | 10 |
| Requests refused with 429 | 100 |

A count must also reach 4 times the last day's usual, so a busy but normal day stays quiet. A spike that lasts is told again after an hour. Change the numbers under `[access_alerts]`.

## Audit

Logins, failed logins of known accounts, second-factor set-up and checks, logouts, password changes, token creation, revocation and expiry (one `auth.token.expire` row the first time an expired token is refused), master key re-wraps, kill switch changes, manual orders, Telegram links, tax settings, strategy status changes and every admin change write a row to `audit_log` or `status_changes`, with the caller as actor.

Each row also says how the person came in (REQ-API-AUTH-15):

| `credential_kind` | `credential_id` | Who |
| --- | --- | --- |
| `session` | the first 12 characters of the session's hash, never enough to sign in with | the console |
| `token` | the token's id | a personal API token, the MCP server included |
| `legacy` | none | the shared `STONKS_API_TOKEN` |
| `assistant` | none | a tool the chat assistant called |
| `telegram` | none | a command sent to the bot |
| `cli` | none | a command on the server |
| empty | none | the scheduler, background work and rows from before this was recorded |

- **No write goes missing.** A route that writes its own row says what changed. When a write succeeds and its route left no row, the API adds one called `request.write` with the method and the route (`api/audit_trail.py`). Routes that only compute are listed there with the reason they get none. A token also leaves one `auth.token.use` row a day.
- **Reasons.** Changes of status, risk limits and orders, Run now, a trading run and a restore need a reason (REQ-API-WRITE-4). Without one the API answers 422 and nothing changes. Approving waiting orders in the console records a fixed reason, "Approved in the console as the strategy suggested it.", so one order still approves in two taps. A restore from a script without `--reason` still runs, and its row says none was given.
- **Books.** Tax settings, lot picks, execution algos, trade reviews, notes and playbooks record the old and the new value. Free text is recorded as its length only, because the log outlives a deleted account.
- **Append only.** Triggers in the state database refuse an update, a delete and a replace of any row.

Admins read it on System, Audit log (`GET /api/audit`): filter by person, action (exact or a group such as `auth.`), object and dates, newest first, and export the same rows as CSV (`GET /api/audit/export`, at most 100,000 rows; cells a spreadsheet would run as a formula are quoted). Each new search and each export writes its own `audit.search` or `audit.export` row with the filters used. Paging through the same search does not.

Everyone else reads two narrow slices:

- Profile, Signed-in devices, Security history (`GET /api/audit/me`): your own sign-ins, sessions, second factor, passkey, token and account changes, newest first, 20 a page. A row someone else caused says "an admin" or "the system", never their name or address. A wrong password says "someone signed out", since anyone may have typed it. What an admin does to other accounts is not in their own history.
- A portfolio's trail (`GET /api/audit/portfolios/{id}`): every recorded change to that portfolio, for its owner only. Anyone else, admins too, gets 404. Admins use the full log instead.

## Accounts an admin manages

- A person changes their own display name on Profile (`PATCH /api/auth/me`). The change is audited (`user.display_name`).
- An admin changes a person's sign-in email on People with a fresh second factor (`PUT /api/auth/users/{id}/email`). The change is audited (`user.email`, without the addresses), links already sent to the old address stop working, and the person gets a high-urgency alert in their feed, and by push or Telegram when they have them.
- People shows, per person, role, status, authenticator state, last sign-in and the newest API token use. A person with no sign-in and no token use for 90 days (`[auth] dormant_days`) is marked Dormant, so a periodic access review can disable the account.
- When an admin changes someone's role, their next request is checked against the new role. The console asks who it is again on the first refused call, drops the pages and actions the role lost, leaves an admin page for the "No access" page, and says "You do not have access to this" once.

Admins see totals only, and the audit log keeps to that. A row about another person's order, ticket, rebalancing plan, journal, cash flow, tax record, import or broker link shows who did what, when and on which portfolio. Its details read "Only the owner reads the details of this". The table keeps them, and the person's own acts and portfolios show in full (`src/stonks/app/audit_privacy.py`).

## Code strategies

A code strategy is Python a person wrote, so it never runs inside Stonks. It runs in a sandbox worker, one process per strategy, started by `stonks.sandbox` (REQ-STRAT-CODE-7). Any trader may write one once an admin turns on **Python strategies on** under Settings, System (the console override of `[api] allow_code_strategies`, admin only with a fresh second factor, audited with a reason, no restart). The switch works only when Stonks runs on Linux, as in its Docker image. On Windows and macOS it stays off whatever the config, the environment or a stored setting says, the console refuses to turn it on and says why, and the app still starts (`stonks.sandbox.boundary`, REQ-STRAT-CODE-10). The assistant may write one too, and the person confirms each code draft before it is saved.

```mermaid
flowchart LR
  S[Stonks server] -- "calls (pickle)" --> W[Sandbox worker]
  W -- "results (JSON only)" --> S
  W -- "data reads" --> S
  S -- "get_* reads of the lake" --> W
```

What the worker cannot do:

| Layer | What it stops |
|---|---|
| A separate process with a clean environment | Reading the server's memory, secrets (`STONKS_*`, broker keys, API keys) or the server's files by path |
| Windows job object, or `RLIMIT_*` on Linux and macOS | More than `memory_mb` of memory, more than `cpu_seconds` of CPU, any child process (Linux: for a non-root user, which the Docker image is) |
| A fresh network namespace (Linux, when allowed) | Any network at all |
| Landlock file rules (Linux 5.13 or newer, when the kernel has Landlock on) | Reads outside Python, the code on its path and the system libraries, writes outside its own temp directory, and starting any program. The kernel enforces it, so native code cannot go around it |
| A seccomp system call filter (Linux on x86-64 or ARM64) | Sockets, new processes, signals and debugging calls to other processes, reading or changing their limits, new namespaces, and changes to a file's mode, owner, times or extended attributes, even in its own temp directory |
| An audit hook (PEP 578) | Sockets and DNS, starting processes, `ctypes`, the registry, `gc` object walks, raising the limits, reads outside Python and the code on its path, any read of the data, state, artifacts and user code directories, and any write outside its own temp directory |
| A time limit per call (`call_timeout_seconds`, `fit_timeout_seconds`) | A runaway loop. The worker is stopped and the call fails; the server stays up |
| A time limit per run: 60 s for a smoke run (`smoke_timeout_seconds`), 1 hour for a backtest (`backtest_timeout_seconds`), 6 hours for a lab run (`lab_run_timeout_seconds`) | Many slow calls, each inside its own limit. The run is stopped and fails with a sentence that names the limit |
| The server checks every reply | Orders are rebuilt and validated, scores must be finite, a saved artifact may only name files in its own folder. Nothing from the worker is unpickled |

Who reads what:

- The source of a code draft goes to its writer and to admins. It never goes to the assistant or another MCP client, a log line or a notification.
- A person reads one plain sentence when the code fails: the step, the error type and the line. The raw error (it can name paths) is in `error_detail`, which the API sends to admins only.

Its `lake` is a read-only handle: only `get_*` reads and a few others (`members_as_of`, `fund_holdings`, ...) reach the lake the caller passed, so it sees the same point-in-time data as a built-in strategy. No SQL, no writes, no connection.

`tests/integration/test_sandbox_escapes.py` tries each way out on Windows and Linux. `tests/integration/test_sandbox_kernel.py` tries them again on Linux with the kernel layer alone, no audit hook. The worker reports the layers that took effect, the log line `sandbox.started` lists them, and `sandbox.kernel_layer_missing` warns when the kernel gave no Landlock or no filter. The worker still runs then, on the other layers.

What is left:

- The kernel layer covers Linux only. An audit hook is not a hard boundary on its own, so without the kernel layer a bug in CPython or a native library could reach the OS.
- Landlock can only allow folders. A data directory inside a folder the worker may read (a checkout with the data under the code path) rests on the audit hook. The Docker image keeps them apart.
- A bug in the Linux kernel itself is outside what these layers can stop.

Run the Docker image (non-root) for the strongest setup. The limits are under `[sandbox]` in `config/default.toml`.

## Security checks in CI

The security checklist, every level 1 and 2 item of OWASP ASVS 5.0 with its proof or its gap, is [security-asvs.md](security-asvs.md).

Every pull request that touches code runs `pip-audit`, `npm audit` and CodeQL (Python and TypeScript). A new finding of high severity (a CodeQL score of 7.0 or more) fails the build. So does any `pip-audit` finding.

To accept a finding for now, add an entry to `.github/audit/allowlist.json`:

| Field | Meaning |
|---|---|
| `tool` | `codeql`, `npm` or `pip` |
| `id` | the rule or advisory the failing job prints |
| `path` | CodeQL only: the file the finding is in |
| `reason` | why it is safe to wait |
| `expires` | `YYYY-MM-DD`, at most a year away |

After that day the entry stops counting and the build fails again. Fix it, or look at it afresh and write a new reason. `uv run python -m tools.audit_allowlist check` checks the file.

## Strategy artifacts

A strategy's saved files can hold a fitted model, which Python unpickles. Two rules keep that safe:

- A strategy id is also a folder name, so it is checked before any file is written: letters, digits, `_`, `-` and `.`, starting with a letter or digit, with no `..`.
- A strategy loads only from its own folder, `data/artifacts/<id>/`. A path outside it, or a link on the way or inside, is refused. If older files sit elsewhere, move them into that folder.

## Settings

The `[auth]` section of `config/default.toml`. Each value can be overridden by `STONKS_AUTH_<NAME>` in the environment. A list takes its values with commas between them: `STONKS_AUTH_PASSKEY_ORIGINS=https://a.example,https://b.example`.

| Setting | Default |
|---|---|
| `cookie_secure` | true |
| `session_idle_hours` | 12 |
| `session_absolute_days` | 7 |
| `pending_login_minutes` | 10 |
| `step_up_minutes` | 10 |
| `max_failures` | 5 |
| `failure_window_minutes` | 15 |
| `max_consecutive_code_failures` | 100 (5 to 100) |
| `totp_issuer` | Stonks |

Secrets stay in the environment only: `STONKS_SECRET_KEYS`, `STONKS_API_TOKEN`, `STONKS_MCP_TOKEN`, `STONKS_CLI_TOKEN`, `STONKS_SCHEDULER_TOKEN`. See `.env.example`.
