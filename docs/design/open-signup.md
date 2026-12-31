# Open sign-up

Status: backend and console built (migration 067, `signup/`, `quotas/`, account routes, CLI, MCP read tools, cleanup job). Owner decision 2026-12-06: Stonks is not invite only. Anyone who reaches the platform can create an account. Admins can still create accounts.

Read with: [accounts-and-modes.md](accounts-and-modes.md) (users, roles, sessions, 2FA, audit), [live-trading.md](live-trading.md) (live stages and gates), [../security.md](../security.md), [../principles.md](../principles.md), `PRODUCT.md`.

Requirement IDs are `REQ-ACCT-SIGNUP-n`. Section 12 lists them with the tests that prove each one.

## 1. Problem statement

Today an admin creates every account (`POST /api/users`, `stonks users create`, `stonks users bootstrap`). The sign-in page says "No public sign-up. Your admin creates every account." and the landing page says "Private. By invite." That contradicts the owner's decision.

The flow starts when a visitor opens the landing page or the sign-in page and has no account. It ends when that person is signed in with a second factor enrolled, has accepted the current terms and risk notice, and can open a paper portfolio. Live money stays behind the same gates as today: the trader role, a broker connection with a fresh second factor, and the live stage gates.

The design also covers what an open door needs around it: email verification, a fallback when the server has no email, abuse protection, per-user quotas, self-service password reset, data export and account deletion, and the admin's view of new accounts.

## 2. Decisions

| Decision | Why | Rejected |
|---|---|---|
| Sign-up mode is a console-editable setting `open`, `approval` or `closed`, default `open`. | Owner asked for open. An admin can tighten it in one place without a restart. | A TOML-only switch (needs a restart, the owner edits in the console). |
| A new account gets the role in `accounts.signup.default_role`, default `viewer`. Only `viewer` or `trader` are allowed. | A stranger starts with the least that is still useful. `admin` can never be granted by sign-up. | Default `trader` (lab and alerts for anyone on day one). |
| Viewers may run paper: a new scope `paper` and permission `paper.manage` let any role open simulated portfolios and use notify and paper follows on them. Approve and auto modes, manual orders, broker connections and the lab stay trader only. | The task asks for paper trading at the default role. The accounts design already keeps paper follows running for viewers (`user_viewer` pauses only approve and auto). Welcome's "Open a paper portfolio" step needs it. | A new role (`member`): a fourth role touches every policy row and the console's role copy for one difference. |
| Admin-created viewers get `paper.manage` too. | One meaning per role. A viewer's paper book moves no money. | A per-user flag (two sources of truth for one right). |
| Verification and reset links carry a random 32-byte token. Only its SHA-256 is stored, with purpose, expiry and `used_at`. | Single use needs a stored row anyway. Same pattern as sessions and API tokens. The token cannot be forged, which is what a signature would give. | A stateless HMAC-signed token: cannot be single use without a table. |
| The token rides in the URL fragment (`/signup/verify#t=...`) and the page needs one tap ("Confirm my email") to spend it. | Fragments never reach server logs or `Referer`. Mail scanners that prefetch links (Outlook Safe Links and similar) would otherwise spend a single-use token before the person clicks. | Spending the token on GET. |
| Confirming the email does not sign the person in. They sign in next, then enrol the authenticator app. | The link is often opened on a phone while the form was on a desktop. A session from an email link would skip the password. | Auto sign-in from the link. |
| Without working email (no SMTP host and sender, or no `public_base_url`), a sign-up still succeeds and the account waits for an admin. Admins are told. | Never silently broken. Links are never built from the request's `Host` header (host header injection would poison them). | Refusing sign-up when email is missing. |
| Every password goes through one policy: NFKC normalized, 12 to 256 characters, screened against a bundled common and breached password list and context words. No composition rules, no expiry, paste allowed. | NIST SP 800-63B. 12 is above NIST's floor of 8 when a second factor is used, and is the current `MIN_LENGTH`. | zxcvbn scores (a meter is optional in NIST; a hard block on a score is a composition rule in disguise). |
| Personal data never goes into `audit_log` details. Audit rows carry the user id, action, time and IP. | `audit_log` is append only (triggers), so anything written there cannot be erased. The user id stops identifying anyone once the `users` row is scrubbed. | Email in audit details. |
| Account deletion scrubs the `users` row and deletes personal rows. It does not delete the row itself. | Many tables reference `users(id)`. Pseudonymous history (orders of a live book, audit) keeps its foreign keys. | Hard delete of an active account. |
| Pending accounts that never signed in are hard deleted when an admin deletes them or when they expire. | They own nothing. | Scrubbing an empty account. |
| New `users` states use new columns, not new `status` values. | `status` has a `CHECK (status IN ('active','disabled'))`. Changing it means rebuilding `users`, which many tables reference. | A table rebuild. |
| Quotas are settings with defaults plus a per-user override. Admins are exempt. | Open sign-up lets anyone spend vendor credits and CPU. A setting is console-editable. | Quotas per role only. |

## 3. Account lifecycle

```mermaid
stateDiagram-v2
  [*] --> Unverified: sign-up, email works, mode open or approval
  [*] --> AwaitingApproval: sign-up, email not available, or daily cap passed
  Unverified --> Active: link confirmed, mode open
  Unverified --> AwaitingApproval: link confirmed, mode approval
  Unverified --> [*]: not confirmed in 7 days (purged)
  AwaitingApproval --> Active: admin approves
  AwaitingApproval --> [*]: admin deletes (purged)
  Active --> Disabled: admin disables
  Disabled --> Active: admin enables
  Active --> Deleted: person or admin deletes (scrubbed)
  Disabled --> Deleted: admin deletes (scrubbed)
```

Stored as columns on `users` (migration 065):

| Column | Meaning |
|---|---|
| `origin` `'admin'` or `'self'` | Who created the account. Existing rows become `'admin'`. |
| `email_verified_at` | When the link was confirmed. NULL for admin-made accounts (the admin vouched). |
| `approval` `NULL`, `'pending'` or `'approved'` | NULL when no approval was needed. |
| `approved_by`, `approved_at` | The admin and the time. |
| `deleted_at` | Set by erasure. A deleted row has no email, password or second factor. |
| `quota_overrides_json` | Per-user quota overrides set by an admin. |

`sign_in_gate(user)` is the one place that reads them: `ok`, `verify_email`, `awaiting_approval` or `refused` (disabled or deleted).

## 4. User context and variations

| Who or what | What changes |
|---|---|
| Visitor, mode `open`, email works | Sign up, confirm the email, sign in, enrol the authenticator app, save recovery codes, Welcome. |
| Visitor, mode `approval` | Same, but after confirming the email the account waits for an admin. The approval email says it is ready. |
| Visitor, email not available | The form ends on "An admin will review your account". No email is sent. Admins get a notification. The person learns the result by trying to sign in. |
| Visitor, mode `closed` | The landing page has no Create account button. `/signup` shows that sign-up is closed. The API refuses with 403 `signup_closed`. |
| Visitor whose email already has an account | Sees the same screen as a new visitor. If email works, the address gets "You already have an account" with sign-in and reset links. |
| Visitor on a phone | The form is one column. The link is often opened on the same phone in the mail app, which opens the browser, not the installed PWA. The confirm page works without a session for that reason. |
| Returning person with outdated terms | After the second factor, a consent screen comes before anything else. |
| New viewer | Welcome offers a paper portfolio and a follow in notify or paper mode. Live steps say "Ask an admin for the trader role". |
| New trader (when `default_role = trader`) | Welcome as today. Lab and alerts count against quotas. |
| Admin | Gets a notification per account waiting for approval. The People page has a New sign-ups view. |

## 5. Screen-by-screen flow

### 5.1 Landing page (`/landing`)

Exists so a stranger understands what Stonks is before committing an email. The sign-in ticket keeps its place. A "Create account" button sits beside it when the mode is not `closed`. The footer lines "No public sign-up." and "Invited? Use the password your admin sent." are replaced (copy deck L1 to L3). The mode comes from `GET /api/auth/signup`. If that call fails, the button still shows and `/signup` handles the answer.

### 5.2 Sign-in page (`/login`)

Adds "New here? Create an account" below the form and a "Forgot your password?" link (5.9). Two new answers after a correct password: `email_unverified` shows a message with "Send the link again", and `awaiting_approval` shows the waiting message. Neither opens a session. A wrong password, a disabled account and a deleted account all read "Wrong email or password", as today.

### 5.3 Create account (`/signup`)

One screen, so the person sees the whole cost up front. Fields: email, name (what others see in Stonks), password with a show toggle, one unchecked box for the terms, the privacy notice and the risk, links to read the three texts, the hidden honeypot field, and the captcha widget only when a provider is set. The texts open in a sheet without leaving the form, in letters as large and as dark as the form (REQ-ACCT-REG-6). The primary button is "Create account". The length rule shows as helper text under the password. The common-password check runs on submit and returns a field error. Field errors, rate limits and a sign-up that closes mid-form keep every typed value. Rate limits and the closed mode show a form-level message. A success moves to 5.4 or 5.6 by the server's `status`, never by anything the email decides.

### 5.4 Check your email (`/signup/sent`)

Exists because the person's next step happens in another app. It names the address they typed (from the form state, not the server), says the link lasts 24 hours, and offers "Send it again" after 60 seconds and "Use a different email" (back to 5.3 with the fields kept). A reload of this page without form state shows the generic version without the address.

### 5.5 Confirm email (`/signup/verify#t=...`)

Opened from the email. Shows "Confirm my email" as the only action; the token is spent on that tap (POST). Answers: `verified` moves straight to sign-in, which says the email is confirmed (one tap less), `awaiting_approval` moves to 5.6, `link_used` says the link was used and offers Sign in, or Go to Today for someone already signed in, `link_invalid` (expired, unknown, or replaced by a newer link) offers a field to send a new link.

### 5.6 Waiting for approval (`/signup/waiting`)

Reached from 5.3 (no email), 5.5 (mode `approval`) or the sign-in answer. Says an admin will review the account and how the person will hear: by email when email works, otherwise "Try signing in later". No action other than "Back to sign-in".

### 5.7 First sign-in: second factor and codes

The screens of `/login` (`enrol`, then `codes`), then Get set up (`/welcome`) while its steps are open. From there two more steps finish the journey: follow a strategy on a paper portfolio (one tap makes both) and turn on alerts. `tests/e2e/test_journeys_onboarding.py` counts the taps and the time: at most 15 taps and 10 minutes from Create account, at most 10 taps and 5 minutes from this sign-in (REQ-UX-HELP-10, REQ-UX-HELP-12). This is where "mandatory 2FA" is enforced for every human, before any session can do anything (`AuthService.login` opens only a pending session).

### 5.8 Consent screen (inside `/login`, step `consent`)

Shown after the second factor when the account has not accepted the current version of the terms, privacy notice or risk notice. Lists only what changed, each with a link to read it and one checkbox. "Accept and continue" records the acceptance. "Look around without accepting" opens the app to read, and the next change asks again. "Sign out" and "Delete my account" are there too (REQ-ACCT-REG-6). The server enforces it: while consent is due, unsafe requests other than consent, sign-out, export, deletion and whatever only closes a position or stops trading return 403 `consent_required`. Existing admin-made users see it once when terms version 1 ships.

### 5.9 Forgot and reset password (`/password/forgot`, `/password/reset#t=...`)

Forgot: one email field, always answers "If that email has an account, we sent a link". When email is not available the page says to ask an admin instead and has no form. Reset: new password (same policy as 5.3), then "Set password". It spends the token, revokes every session and API token, unlinks Telegram (as an admin reset does today), and moves to Sign in. The second factor is not reset by this flow; a lost phone still needs recovery codes or an admin.

### 5.10 Welcome (`/welcome`)

Exists today. For a viewer, the live steps change to a line that names the trader role and who grants it. Paper portfolio and follow steps work (REQ 17).

### 5.11 Profile: Your data (`/profile`, section "Your data")

Two actions. "Download my data" asks for a fresh second factor, starts an export job, and shows the job's progress (the existing jobs indicator); when done, "Download" is offered for 24 hours (REQ-ACCT-REG-10). "Delete my account" opens a ticket-style dialog: what is deleted, what is kept and why, the positions that stay at the broker ("These stay at your broker account"), a link to download data first, the typed phrase `DELETE`, the password, then a fresh second factor. If the person owns a broker portfolio above the `broker_paper` stage or with open orders, the dialog says what to close first and the button stays off. After that every session ends and the landing page shows "Your account will be deleted in 7 days. Sign in before then to keep it." Signing in within 7 days cancels the deletion (REQ-ACCT-REG-9). The section also shows quota use against limits ("Lab runs today 3 of 20").

### 5.12 People: New sign-ups (`/admin/users?view=signups`)

A view of the existing People page, listing self-service accounts newest first with pending approvals on top. Columns: name, email, created, email confirmed, approval, last sign-in. Row actions: Approve (pending only), Disable, Delete. Approve and Delete need a fresh second factor (`users.manage` is step-up today). Delete on a pending account removes it; on an active account it runs the same erasure as 5.11. The nav item shows a count of pending approvals.

### 5.13 System settings: Sign-up and quotas

A new group in the existing admin settings page: mode, default role, disposable email policy, daily account cap, captcha provider (the secret stays in the environment), unverified account lifetime, and the quota defaults. Changing mode to `closed` takes effect within the settings poll (2 s).

## 6. Interaction specifications

| Moment | Change | Timing |
|---|---|---|
| Field validation on the sign-up form | Email format and password length checked on blur and on submit. Errors clear as soon as the value is valid. | On blur; clear on input |
| Submit | Button shows "Creating account" and is disabled until the answer. A second submit is ignored. | Until the response |
| Common-password error | Field error under the password, focus moves to the password field, the value is cleared. | On response |
| Send the link again | Disabled for 60 s after each send, with the seconds left in the label. | 60 s |
| Confirm my email | One POST; the button shows "Confirming". | Until the response |
| Rate limited | Form-level message with the minutes left from `Retry-After`. The button stays enabled; a retry before then gets the same message. | `Retry-After` |
| Delete account | Button enabled only when the phrase matches exactly and nothing blocks deletion. The step-up dialog follows. | On input |
| Export ready | The jobs indicator finishes; the Download button appears. Download links expire at 24 hours and the button then reads "Expired, request again". | Job end; 24 hours |
| Approve in the admin list | The row moves out of Pending in place after success. | On response |

No motion is required beyond the existing step transitions of `/login`.

## 7. Multi-channel map

| Handoff | What passes |
|---|---|
| Browser form to email | The verification token in the link fragment, the person's chosen name for the greeting, nothing else. |
| Email to browser (often phone mail app to phone browser) | The token only. No session, no email address in the URL. |
| Server to admins | A `system` notification "New account waits for approval" with the account's display name and a link to New sign-ups. It goes to every channel each admin has on (web push, email, Telegram, webhook) and to the in-app list, which needs no channel. |
| Admin approval to the person | An "Your account is ready" email when email works. Otherwise nothing; the person finds out at sign-in. |
| Profile to download | The export file through an authenticated download, never by email. |

## 8. Backend design

### 8.1 Settings

Owned by a new block, `src/stonks/signup/settings.py` (`[accounts.signup]`) and `src/stonks/quotas/settings.py` (`[accounts.quotas]`), nested into `config.py` and `config/default.toml`. Every key below is in the console-editable catalog under a new group `accounts`.

| Key | Default | Notes |
|---|---|---|
| `accounts.signup.mode` | unset | `open`, `approval`, `closed`. Unset: `open` with HTTPS and email, `approval` otherwise; `open` without both works as `approval` (Owner S5). |
| `accounts.signup.default_role` | `trader` | `viewer` or `trader`. A validator refuses `admin`. Real money waits for the account checks the person clears alone (Owner S1, S10). |
| `accounts.signup.disposable_email` | `allow` | `allow` or `block` (Owner S7). |
| `accounts.signup.blocked_domains`, `allowed_domains` | `[]` | Admin lists. `allowed_domains`, when set, wins over everything. |
| `accounts.signup.max_new_accounts_per_day` | unset (no cap, Owner S7) | Past it, new accounts wait for approval and admins get one "sign-up surge" alert per day. |
| `accounts.signup.per_ip_per_hour`, `per_ip_per_day` | unset (no limit, Owner S7) | Sign-up attempts from one client IP. |
| `accounts.signup.emails_per_address_per_hour`, `per_day` | unset (no limit, Owner S7) | Verification, already-registered and reset emails to one address. |
| `accounts.signup.verify_link_hours` | `24` | |
| `accounts.signup.resend_per_hour` | `5` | New confirm links one account may ask for an hour |
| `accounts.signup.reset_link_minutes` | `30` | |
| `accounts.signup.invite_link_hours` | `72` | Link that invites a person an admin added |
| `accounts.signup.recovery_link_hours` | `24` | Link that confirms a lost second factor reset |
| `accounts.signup.recovery_wait_hours` | `72` | Wait before that reset takes effect, cancellable when signed in |
| `accounts.signup.unverified_days` | `7` | Then the account is purged. |
| `accounts.signup.captcha` | `none` | `none`, `turnstile`. Only a provider without puzzles (REQ-QUAL-A11Y-7). Site key in settings, secret in `STONKS_CAPTCHA_SECRET`. |
| `accounts.signup.notify_admins` | `approval_only` | `approval_only` or `every_account`. |
| `accounts.signup.contact_email` | unset | Shown on the public contact page. Set in the console, never in the repository (Owner QUAL9). |
| `accounts.signup.terms_version`, `privacy_version`, `risk_version` | `1` | Bumping one makes everyone accept it again. |
| `accounts.signup.password_screen_online` | `false` | Adds the Have I Been Pwned range check (k-anonymity, network). |
| `accounts.quotas.lab_jobs_per_day` | unset (no limit, Owner S6) | Backtests, lab runs and sweeps submitted. |
| `accounts.quotas.lab_jobs_running` | unset (no limit, Owner S6) | Queued or running at once. |
| `accounts.quotas.vendor_credits_per_day` | unset (no limit, Owner S6) | EODHD cost units spent by on-demand fetches the user starts (`--ensure-data`, universe ensure). |
| `accounts.quotas.price_alerts_active` | unset (no limit, Owner S6) | |
| `accounts.quotas.screen_alerts_active` | unset (no limit, Owner S6) | |
| `accounts.quotas.assistant_messages_per_day` | unset (no limit, Owner S6) | Messages, new answer versions and side questions in the assistant chat. A queued message taken back before it starts is given back. |
| `accounts.quotas.data_exports_per_day` | unset (no limit, Owner S6) | |
| `accounts.quotas.portfolios_active` | unset (no limit, Owner S6) | Books not archived. |
| `accounts.quotas.subscriptions_active` | unset (no limit, Owner S6) | Strategy follows that are on. |

Quota values: an integer limit, `0` means none allowed, empty means no limit. Days are UTC (the EODHD counter resets at midnight UTC). Admins are exempt. `users.quota_overrides_json` overrides single keys for one user.

### 8.2 Migration 065 (state)

`065_open_signup.sql` (next free number on origin/main today; renumber at commit if another lands first):

- `users`: `origin`, `email_verified_at`, `approval`, `approved_by`, `approved_at`, `deleted_at`, `quota_overrides_json` (section 3). `origin` is `TEXT NOT NULL DEFAULT 'admin' CHECK (origin IN ('admin','self'))`; `approval` has `CHECK (approval IS NULL OR approval IN ('pending','approved'))`.
- `account_tokens (id, user_id, purpose CHECK IN ('verify_email','reset_password'), token_hash UNIQUE, created_at, expires_at, used_at, revoked_at)`. Issuing a token revokes the user's older live tokens of the same purpose.
- `consents (id, user_id, kind CHECK IN ('terms','privacy','risk'), version, accepted_at, ip)`, append only by triggers like `audit_log`. Erasure keeps the rows (they prove what a now-pseudonymous id accepted).
- `signup_attempts (id, kind CHECK IN ('signup','email_send','reset_request'), email_hash, ip, created_at)` for rate limits. `email_hash` is SHA-256 of the normalized email, so the table holds no address. Pruned after 30 days.
- `usage_counters (user_id, kind, day, used, PRIMARY KEY (user_id, kind, day))` for per-day quotas that no existing table counts (vendor credits, assistant messages). Lab jobs and alerts are counted from `jobs` and their own tables.
- `account_exports (id, user_id, job_id, status, path, created_at, expires_at, downloaded_at)`. `path` relative to the data dir, like artifacts.

### 8.3 Seams (new ABCs)

| Seam | Default | Other implementations |
|---|---|---|
| `PasswordScreen` (`signup/password_screen.py`) | `CommonPasswordList`: a bundled list of the most common breached passwords (gzip, package data), plus context words (the email's local part, the name, "stonks"). | `HibpRangeScreen` (online, off by default; tests use a fake). The build lane checks first whether a maintained library ships an offline list; if one does, it goes behind this seam instead of a bundled file. |
| `EmailDomainPolicy` (`signup/email_policy.py`) | Syntax and normalization by `email-validator` with deliverability lookups off; disposable domains from the `disposable-email-domains` package; admin allow and block lists. | |
| `CaptchaVerifier` (`signup/captcha.py`) | `NoCaptcha`, always passes. | `TurnstileVerifier` over `httpx2`. When a provider is on, `api/csp.py` adds its origin to `script-src` and `frame-src`. |
| `TransactionalMailer` (`signup/mailer.py`) | Sends account emails through the notify outbox (retries) on a new category `account`, which ignores notification preferences, quiet hours and dedupe, and goes to email only. | A fake for tests and e2e that records messages. |

No vendor type leaves these modules.

### 8.4 Services

- `SignupService` (`signup/service.py`): `config()`, `sign_up()`, `confirm_email()`, `resend()`, `forgot_password()`, `reset_password()`, `approve()`, `delete_pending()`, `purge_unverified()`. Uses `AuthService` helpers for hashing and session revocation, never its own copies.
- `sign_up` always runs the argon2 hash, writes or skips rows, and queues mail through the outbox, so new and existing emails take the same time and give the same answer. An existing self-service account still `Unverified` gets a fresh link instead of the already-registered email.
- `AuthService.login`: after the password check, `sign_in_gate` decides. `verify_email` and `awaiting_approval` raise `AccountNotReady(code)` (HTTP 403 with that code) only after a correct password, so the codes reveal nothing to someone without it.
- `AuthService` and every other place a password is set (`_create_user`, `change_password`, `reset_password`, `bootstrap_admin`, `set_password_by_email`) use `PasswordPolicy.check(password, email, name)`. `PasswordHasher.verify` tries the NFKC form, then the raw form for hashes made before this change, and rehashes the NFKC form on a raw match.
- `ConsentService` (`accounts/consents.py`): `due(user_id)`, `accept(user_id, kinds, ip)`. `principal_for_session` and API token principals carry `consent_due`; `authorize` refuses unsafe requests with 403 `consent_required` except on the allowed routes (5.8).
- `QuotaService` (`quotas/service.py`): `check(principal, kind, amount=1)` raises `QuotaExceeded` (HTTP 429 `quota_exceeded`, `Retry-After` to the next UTC midnight for daily kinds) and `record(...)`. Called from `LabService.submit_backtest`, `submit_lab_run`, `submit_sweep`, the assistant chat, price alert and screen alert creation, universe ensure (credits from the existing cost table), and data export. `usage(principal)` feeds `GET /api/account/quotas`.
- `DataExportService` (`accounts/data_export.py`): a job that writes a zip of the user's own rows as JSON (profile without secrets, consents, portfolios, subscriptions, orders, fills, journal, watchlists, alerts, notification preferences, push devices without keys, API token names, own audit rows) plus the existing CSV exports per portfolio, and a `README.txt`. Files live under `<data dir>/exports/<user_id>/`, are deleted at expiry by the cleanup job.
- `AccountErasure` (`accounts/erasure.py`): one transaction. Refuses while the user is the last active admin, or owns a broker portfolio above `broker_paper` or with open orders. Then: revoke sessions and API tokens; pause and delete subscriptions; delete broker connections and credentials, push subscriptions, Telegram links, notification preferences, price and screen alerts, watchlists, account tokens, exports and their files, unpromoted Studio drafts; delete simulated portfolios with their orders, fills, snapshots and journal; keep broker portfolios' orders and fills under the user id; scrub the row (`email = NULL`, `display_name = 'Deleted user'`, password, TOTP and recovery codes cleared, `status = 'disabled'`, `deleted_at`). Registered strategies stay in the shared catalog.
- Scheduler job `account_cleanup` (daily): purge unverified accounts past `unverified_days`, expire exports, prune `signup_attempts` and spent tokens older than 30 days.
- Health check `signup_email`: warns when the mode is not `closed` and email is not available, and when approvals have waited more than 48 h.

### 8.5 API

Public (`auth.public_router`, no principal, CSRF not needed because no session):

| Route | Answer |
|---|---|
| `GET /api/auth/signup` | `{mode, email_available, captcha: {provider, site_key}, versions: {terms, privacy, risk}, password: {min, max}}` |
| `POST /api/auth/signup` | 202 `{status: "check_email" or "awaiting_approval"}`. 422 field errors (`email_invalid`, `email_domain_blocked`, `password_too_short`, `password_too_long`, `password_common`, `consent_missing`). 403 `signup_closed`, 403 `captcha_failed`, 429 `rate_limited`. |
| `POST /api/auth/signup/verify` `{token}` | 200 `{status: "verified" or "awaiting_approval"}`; 400 `link_used` or `link_invalid`. |
| `POST /api/auth/signup/resend` `{email}` | 202 always (429 when limited). |
| `POST /api/auth/password/forgot` `{email}` | 202 always; 409 `email_unavailable` when the server has no email (this says nothing about the address). |
| `POST /api/auth/password/reset` `{token, password}` | 204; 400 `link_used` or `link_invalid`; 422 password errors. |
| `GET /api/auth/legal/{kind}` | The current text and version of `terms`, `privacy` or `risk` from `config/legal/<kind>.md`. |
| `GET /api/auth/contact` | `{email}`: the address in `accounts.signup.contact_email`, or null. |

Signed in (`auth.router` and a new `account` router):

| Route | Permission |
|---|---|
| `GET /api/auth/consents`, `POST /api/auth/consents` | `account.self` (any role, session only) |
| `GET /api/account/quotas` | `data.read` |
| `POST /api/account/exports`, `GET /api/account/exports`, `GET /api/account/exports/{id}/download` | `account.export` (any role, session only, step-up to create) |
| `DELETE /api/account` `{confirm: "DELETE"}` | `account.delete` (any role, session only, step-up) |
| `GET /api/users?origin=self&approval=pending` | `users.read` (existing route, new filters and fields) |
| `POST /api/users/{id}/approve` | `users.manage` |
| `DELETE /api/users/{id}` | `users.manage` (purge when pending, erasure otherwise) |
| `PATCH /api/users/{id}/quotas` | `users.manage` |

Policy changes in `auth/policy.py` and `auth/principal.py`: new `ApiScope.PAPER` held by every role and listed in `WRITE_SCOPES`; new permissions `paper.manage`, `account.self`, `account.export`, `account.delete`. `create_portfolio` and `rename_portfolio` move to `paper.manage`, with the service refusing `kind = 'broker'` unless the principal holds `portfolio.manage`. `subscribe` and `update_subscription` move to `paper.manage`, with the service requiring `portfolio.trade` for `approve` and `auto` and for any broker portfolio. Nothing else changes for viewers.

CLI: `stonks users signups [--pending]`, `stonks users approve --email E`, `stonks users delete --email E --reason "..." --yes` (erasure), `stonks users export --email E --out FILE`. MCP gets no sign-up tools; `GET /api/account/quotas` is readable by the existing read tools.

### 8.6 Audit actions

Every step writes one `audit_log` row in the same transaction as the change. `details` never hold an email, name or password.

| Action | Actor | Details |
|---|---|---|
| `signup.created` | `user:<new id>` | `{role, mode, status}` |
| `signup.blocked` | `anonymous` | `{reason: honeypot, rate_limited, closed, captcha, domain, cap}` with `ip`. One row per address and reason in an hour, and at most 200 rows an hour |
| `signup.email_sent` | `service:system` | `{purpose: verify, already_registered, approved, reset}` |
| `signup.email_verified` | `user:<id>` | `{}` |
| `signup.approval_requested` | `service:system` | `{reason: mode, no_email, cap}` |
| `signup.approved` | `user:<admin>` | `{}` |
| `signup.purged` | admin or `service:scheduler` | `{reason: admin, unverified}` |
| `consent.accepted` | `user:<id>` | `{kind, version}` |
| `auth.password.reset_requested`, `auth.password.reset_done` | `anonymous` or `user:<id>` | `{}` |
| `account.export.requested`, `.ready`, `.downloaded`, `.expired` | user or service | `{export_id}` |
| `account.deleted` | user or admin | `{by: self or admin, kept: [...]}` |
| `quota.exceeded` | `user:<id>` | `{kind, limit}` (at most one row per user, kind and day) |
| `user.quotas` | `user:<admin>` | `{overrides}` |

Settings changes are already audited by `config_overrides`.

## 9. State inventory

| Where | State | What the person sees and can do | Recovery and timing | Severity |
|---|---|---|---|---|
| Every public page | API unreachable | Form-level message (D20); inputs kept. | Retry by submitting again. | Major |
| Every public page | Rate limited | Message with minutes left (D9). | Wait for `Retry-After`. | Major |
| Landing | Mode `closed` | No Create account button; footer D3. | None needed. | Minor |
| Landing | Signup config call failed | Button shown; `/signup` decides. | | Minor |
| Sign-up form | Mode `closed` | The form is replaced by D4 and a Sign in link. | | Major |
| Sign-up form | Email syntax wrong | Field error D5. | Fix in place. | Major |
| Sign-up form | Disposable or blocked domain | Field error D6. Same message for both. | Use another address. | Major |
| Sign-up form | Password too short or too long | Helper text turns to error D7. | Fix in place. | Major |
| Sign-up form | Common or breached password | Field error D8; field cleared and focused. | Choose another. | Major |
| Sign-up form | A notice not accepted | Error under the unchecked box D10. | Check it. | Major |
| Sign-up form | Captcha failed or expired | D11; widget resets. | Solve it again. | Major |
| Sign-up form | Honeypot filled | The normal success screen; nothing is created. | None (a bot). | Minor |
| Sign-up form | Email already has an account | The normal success screen. Email S3 goes to that address when email works. | Sign in or reset from the email. | Critical (enumeration) |
| Sign-up form | Daily cap passed | 5.6 waiting screen; admins get one surge alert per day. | Admin approves. | Major |
| Check your email | Reloaded without form state | Generic text without the address. | | Minor |
| Check your email | Mail not arriving | "Send it again" after 60 s; "Use a different email". | Per-address limits apply. | Major |
| Confirm email | Opened by a mail scanner | Nothing spent; the page needs a tap. | | Critical |
| Confirm email | Link used before | D13 with Sign in. | | Major |
| Confirm email | Link expired, unknown or replaced | D14 with an email field to send a new one. | | Major |
| Confirm email | Account purged meanwhile | Same as D14. A new link request creates nothing; the person signs up again. | | Minor |
| Confirm email | Mode changed to `approval` or `closed` since sign-up | The link still works; the account waits for approval. | Admin approves. | Minor |
| Sign-in | Correct password, email not confirmed | D15 with "Send the link again". | | Major |
| Sign-in | Correct password, waiting for approval | D16. | | Major |
| Sign-in | Disabled or deleted account | "Wrong email or password" (unchanged). | | Minor |
| Sign-in | Consent due | Consent step (5.8). | Accept or sign out. | Major |
| Consent | An API call made while consent is due | 403 `consent_required`; the console routes to the consent step. | | Major |
| Waiting for approval | Server without email | D17 says to try signing in later. | Admin approves. | Major |
| Forgot password | Server without email | D18 in place of the form. | Ask an admin. | Major |
| Reset password | Link used, expired or replaced | D13 or D14. | Request a new link. | Major |
| Welcome (viewer) | Live step | D19 names the trader role and the admin. | | Minor |
| Profile, Your data | Export limit reached | Button disabled with "One export per day. Next at 00:00 UTC." in local time. | | Minor |
| Profile, Your data | Export failed | Job error sentence; "Try again". | | Major |
| Profile, Your data | Export expired | "Expired, request again". | | Minor |
| Profile, Your data | Deletion blocked by a live portfolio | D21 names each portfolio and what to do. | Demote to `broker_paper` or cancel open orders. | Critical |
| Profile, Your data | Last admin tries to delete | D22. | Make another admin first. | Critical |
| Any lab, alert, assistant action | Quota reached | D23 with the limit and when it resets. | Wait, or ask an admin. | Major |
| New sign-ups (admin) | No accounts | Empty state D24. | | Minor |
| New sign-ups (admin) | Approving an account that was deleted meanwhile | 404; the row leaves the list with "This account no longer exists." | | Minor |
| System settings | Email not available while mode is `open` | Warning under the mode: new accounts will wait for approval. | Configure SMTP and `public_base_url`. | Major |

## 10. Edge case catalog

| Scenario | Design | Severity |
|---|---|---|
| Two sign-ups with the same email at the same time | The `UNIQUE` email column decides; the loser gets the same 202 and the existing-account path. | Major |
| Same form submitted twice (double tap) | Button disabled while busy; the second request takes the existing-account path. | Minor |
| Sign-up started in two tabs | Each send revokes the older link; only the newest works (D14 for the old one). | Minor |
| Link opened on a different device than the form | Works: no session needed. | Major |
| Email in mixed case or with spaces | `normalize_email` before every lookup and hash. | Major |
| Unicode or very long names | Name 1 to 80 characters after trim, any script, no HTML rendering. | Minor |
| Password with emoji or non-Latin letters | Allowed; NFKC normalized; length counts code points. | Major |
| Proxy in front of the server | Per-IP limits use `client_ip`, which already applies trusted `X-Forwarded-For` only. | Critical |
| Many sign-ups from rotating IPs | Per-address and daily global caps still hold; past the cap, accounts wait for an admin. | Major |
| Admin changes `default_role` to `trader` | Applies to new accounts only. | Minor |
| Admin demotes a self-service trader to viewer | Existing rule pauses approve and auto follows; paper continues. | Minor |
| Deleted person signs up again with the same email | Allowed: the scrubbed row has no email. A new id is created. | Minor |
| Terms version bumped while a person is mid-session | Their next unsafe request returns `consent_required`; the console shows the consent step without losing the page. | Major |
| Outbox down when a verification email is queued | The outbox retries with backoff; resend is available after 60 s. | Major |
| `public_base_url` changes after links were sent | Old links point at the old origin; they expire in 24 h. | Minor |
| Existing users on upgrade | `origin = 'admin'`, no approval, consent due once. | Major |

## 11. Copy

Voice: plain, short, calm. Say what happened and what to do. Never say whether an email has an account. No em dashes.

Terms: "account" (never "profile" for the login identity), "sign up" (verb), "Create account" (button), "sign in", "authenticator app", "paper portfolio", "admin". The role names are Viewer, Trader and Admin as on the People page.

### Copy deck

| ID | Where | Text |
|---|---|---|
| L1 | Landing button | Create account |
| L2 | Landing, under the sign-in ticket | New to Stonks? Create an account. It's free and starts with paper money. |
| L3 | Landing strip label (replaces "Private. By invite.") | Paper first. Live only after checks. |
| L4 | Sign-in footer (replaces "No public sign-up...") | New here? Create an account |
| L5 | Sign-in link | Forgot your password? |
| F1 | Sign-up title | Create your Stonks account |
| F2 | Lead | You start with paper money, the lab and screens. Real money is your own responsibility: it needs a broker and every live check. |
| F3 | Email label / helper | Email / We send a link to confirm it. |
| F4 | Name label / helper | Name / Shown to admins and in your portfolios. |
| F5 | Password label / helper | Password / At least 12 characters. A short sentence works well. |
| F6 | The one checkbox | I accept the Terms and the Privacy notice, and I understand trading can lose money and Stonks gives no financial advice. |
| F8 | Button / busy | Create account / Creating account |
| F9 | Below the button | You will set up an authenticator app when you first sign in. |
| D1 | Check your email title | Check your email |
| D2 | Body | We sent a link to {email}. It works for 24 hours. |
| D2a | Body, no address known | We sent a link to the email you entered. It works for 24 hours. |
| D2b | Actions | Send it again / Send again in {n} s / Use a different email |
| D3 | Landing and sign-in when closed | Need an account? Ask an admin. |
| D4 | Sign-up when closed | Sign-up is closed right now. Ask an admin for an account. |
| D5 | Email error | Enter an email address like name@example.com. |
| D6 | Domain error | We can't accept this email provider. Use another address. |
| D7 | Length errors | Use at least 12 characters. / Use at most 256 characters. |
| D8 | Common password | This password is too common or has appeared in a data leak. Choose another one. |
| D9 | Rate limited | Too many tries. Try again in {minutes} minutes. |
| D10 | Consent missing | Accept this to create an account. |
| D11 | Captcha | We couldn't check that you are a person. Try the check again. |
| D12 | Confirm page | Confirm your email / Confirm my email / Confirming |
| D12a | Confirmed (on the sign-in page) | Email confirmed. Sign in to set up your authenticator app. |
| D13 | Link used | This link was already used. If your email is confirmed, you can sign in. |
| D13a | Link used, signed in | This link was already used. You are signed in. / Go to Today |
| D14 | Link invalid | This link has expired or was replaced by a newer one. Enter your email and we'll send a new link. / Send new link |
| D15 | Sign-in, not confirmed | Confirm your email first. Check your inbox for our link. / Send the link again |
| D16 | Sign-in, waiting | Your account is waiting for an admin to approve it. |
| D17 | Waiting page | An admin will review your account. We'll email you when it's ready. / (no email) An admin will review your account. Try signing in later. |
| D18 | Forgot, no email | This server can't send email. Ask an admin to reset your password. |
| D18a | Forgot, sent | If that email has an account, we sent a link. It works for 30 minutes. |
| D18b | Reset | Choose a new password / Set password / Password changed. Sign in with your new password. |
| D19 | Welcome, viewer live step | Live trading needs the Trader role. Ask an admin. |
| D20 | Network | Can't reach Stonks. Check your connection or Tailscale, then try again. |
| D21 | Deletion blocked | Close your live portfolio first: {portfolio} is at the {stage} stage. Move it back to broker paper or cancel its open orders. |
| D22 | Last admin | You are the only admin. Make someone else an admin first. |
| D23 | Quota | You've used {used} of {limit} {kind} today. It resets at {time}. Ask an admin for a higher limit. |
| D24 | Admin empty | No new sign-ups. New accounts show here. |
| C1 | Consent step | We updated {document}. Read it and accept to continue. / Accept and continue / Look around without accepting / Sign out / Delete my account |
| P1 | Your data | Download my data / We'll ask for a code from your authenticator app. The file is ready for 7 days. |
| P2 | Delete dialog title / button | Delete your account? / Delete account |
| P3 | Delete dialog body | This signs you out everywhere, turns off your follows and cancels your working paper orders now. Sign in within 7 days to keep your account. After that we delete your email, name, password, follows, alerts, watchlists, broker connections and the notes you wrote. It can't be undone. Kept without your name: your orders and fills, your alert feed and the security log. Download your data first. Type DELETE to confirm. |
| P4 | After deletion (landing) | Your account will be deleted in 7 days. Sign in before then to keep it. |
| P5 | Sign-in while a deletion waits | Keep your account? / Your account will be deleted on {date}. Keep it? / Keep my account / Delete it as planned |
| A1 | People view | New sign-ups / Waiting for approval / Approve / Disable / Delete |
| A2 | Admin notification | New account waits for approval: {name}. / Open New sign-ups |
| A3 | Surge alert | More than {cap} accounts today. New ones wait for approval. |
| S1 | Email: verify (subject / body) | Confirm your Stonks email / Hi {name}, confirm your email to finish creating your account: {link} The link works for 24 hours. If you didn't sign up, ignore this email. |
| S2 | Email: approved | Your Stonks account is ready / Hi {name}, an admin approved your account. Sign in: {link} |
| S3 | Email: already registered | Someone tried to create a Stonks account / Someone tried to create an account with this email. You already have one. Sign in: {link} Forgot your password? {reset link} If this wasn't you, ignore this email. |
| S4 | Email: reset | Reset your Stonks password / Use this link to choose a new password: {link} It works for 30 minutes. If you didn't ask, ignore this email. Your password stays the same. |

Strings with `{...}` take data; D2, D21 and D23 grow most in translation. Legal texts (`config/legal/*.md`) are the owner's to write; the build ships version 1 drafts marked for review.

## 12. Requirements

| ID | Requirement | Proved by |
|---|---|---|
| REQ-ACCT-SIGNUP-1 | `accounts.signup.mode` is `open`, `approval` or `closed`, default `open`, console-editable, read on every request. | unit: settings and catalog; integration: mode switch without restart |
| REQ-ACCT-SIGNUP-2 | `GET /api/auth/signup` returns mode, email availability, captcha, versions and password limits without a session. | integration |
| REQ-ACCT-SIGNUP-3 | Sign-up page at `/signup`, linked from sign-in and landing; links hidden when closed; works at 360 px with 44 px targets. | console unit; e2e journey; accessibility test |
| REQ-ACCT-SIGNUP-4 | The form takes email, name, password, terms and privacy acceptance, risk acceptance, a honeypot and an optional captcha token. | integration |
| REQ-ACCT-SIGNUP-5 | Password policy per NIST 800-63B: 12 to 256 code points after NFKC, any characters, paste allowed, no composition rules, no expiry, no hints; one `PasswordPolicy` used by every path that sets a password; legacy hashes still verify. | unit |
| REQ-ACCT-SIGNUP-6 | Passwords are screened offline against a bundled common and breached list and context words behind `PasswordScreen`; the online range check is off by default. | unit with fake screen |
| REQ-ACCT-SIGNUP-7 | Emails are normalized and syntax-checked with no network lookup. | unit |
| REQ-ACCT-SIGNUP-8 | Disposable domains are blocked when `disposable_email = block` (default); admin allow and block lists apply. | unit |
| REQ-ACCT-SIGNUP-9 | Sign-up, resend and forgot answers are identical in body, status and work done (argon2 always runs) for new and existing emails; the existing address gets S3. | integration with timing tolerance |
| REQ-ACCT-SIGNUP-10 | Verification and reset tokens: 32 random bytes, SHA-256 stored, purpose bound, single use, expiring, newest only, carried in the URL fragment and spent by POST. | unit |
| REQ-ACCT-SIGNUP-11 | Confirming the email activates the account in `open` mode and moves it to approval in `approval` mode; it never opens a session. | integration |
| REQ-ACCT-SIGNUP-12 | Resend is enumeration safe and limited per address. | integration |
| REQ-ACCT-SIGNUP-13 | Without SMTP or `public_base_url`, sign-up succeeds, the account waits for approval, admins are notified in-app and on their channels, and the health check warns. Links are never built from the request host. | integration; unit: health |
| REQ-ACCT-SIGNUP-14 | Sign-in with a correct password refuses unconfirmed and pending accounts with `email_unverified` or `awaiting_approval` and opens no session; disabled and deleted accounts get the usual wrong-password answer. | unit |
| REQ-ACCT-SIGNUP-15 | Every new account enrols TOTP and receives recovery codes at first sign-in before any full session (existing flow, covered for self-service accounts). | integration |
| REQ-ACCT-SIGNUP-16 | New accounts get `accounts.signup.default_role` (`viewer` default); `admin` is refused by the settings validator. | unit |
| REQ-ACCT-SIGNUP-17 | Scope `paper` and permission `paper.manage` let every role open simulated portfolios and use notify and paper follows; broker portfolios, approve and auto, manual orders and connections still need trader permissions. | unit: policy table; integration: viewer paper journey |
| REQ-ACCT-SIGNUP-18 | Nothing in sign-up bypasses live gates: live needs the trader role, a step-up broker connection, the live stage gates and 20 paper days for auto. | integration: viewer and new trader refused live actions |
| REQ-ACCT-SIGNUP-19 | Terms, privacy and risk acceptance stored append only with kind, version, time and IP; a version bump makes consent due; unsafe requests get `consent_required` until accepted. | unit; integration |
| REQ-ACCT-SIGNUP-20 | Rate limits per IP (hour and day), per address (hour and day) and a daily new-account cap that diverts to approval; 429 with `Retry-After`. | unit with fake clock |
| REQ-ACCT-SIGNUP-21 | A filled honeypot returns the normal answer, creates nothing, sends nothing and writes `signup.blocked`. | integration |
| REQ-ACCT-SIGNUP-22 | `CaptchaVerifier` seam, `none` by default; a Turnstile adapter, which shows no puzzle; secret from the environment only; CSP allows the provider only when on. | unit with fake HTTP |
| REQ-ACCT-SIGNUP-23 | Self-service password reset by email, enumeration safe; a reset revokes sessions, tokens and the Telegram link; without email the page says to ask an admin. | integration |
| REQ-ACCT-SIGNUP-24 | Data export of the person's own data as a job, after step-up, at most `data_exports_per_day`, downloadable for 7 days, then deleted. | integration |
| REQ-ACCT-SIGNUP-25 | Account deletion by the person (typed `DELETE` plus step-up) or an admin; refused for the last admin and for live portfolios above `broker_paper` or with open orders; scrubs personal data as in 8.4. | integration over every table listed |
| REQ-ACCT-SIGNUP-26 | Unverified accounts are purged after `unverified_days`; spent tokens and attempts are pruned after 30 days; expired exports are deleted. One record or step that fails is reported and the rest go on. | unit: cleanup job; `tests/integration/signup/test_cleanup.py` |
| REQ-ACCT-SIGNUP-27 | Per-user quotas for lab jobs, running lab jobs, vendor credits, price alerts, screen alerts, assistant messages and exports, with defaults, per-user overrides, admin exemption, 429 `quota_exceeded`, and `GET /api/account/quotas`. | unit per call site; integration |
| REQ-ACCT-SIGNUP-28 | Admins see new sign-ups with approve, disable and delete, a pending count in the nav, and a notification per account waiting for approval. | integration; console unit; e2e |
| REQ-ACCT-SIGNUP-29 | Every step writes the audit action in 8.6 in the same transaction, with no email, name or password in details. | unit: audit rows per step |
| REQ-ACCT-SIGNUP-30 | All sign-up and quota settings in a console group "Sign-up and quotas", validated, audited, never holding secrets. | unit: catalog; console unit |
| REQ-ACCT-SIGNUP-31 | Copy in section 11 is used as written; no em dashes; PRODUCT.md, the roadmap decision of 2026-09-27, security.md, operations.md and accounts-and-modes.md say sign-up is open. | console unit; docs review |
| REQ-ACCT-SIGNUP-32 | CLI `stonks users signups`, `approve`, `delete`. | unit: CLI |
| REQ-ACCT-SIGNUP-33 | Account emails go through the outbox on category `account`, which ignores preferences, quiet hours and dedupe, and only to email. | unit |
| REQ-ACCT-SIGNUP-34 | Default test runs stay hermetic: fake mailer, fake captcha, fake breach range API. | CI |

## 13. Build lanes

The backend lane lands the API contract first (routers, schemas, regenerated client) as an early commit; the console lane builds against section 8.5 with mocked services until then. No file is owned by both.

### Backend lane

- `src/stonks/store/migrations_sqlite/065_open_signup.sql`
- `src/stonks/signup/` (new): `__init__.py`, `settings.py`, `service.py`, `tokens.py`, `password_screen.py`, `data/common-passwords.txt.gz`, `email_policy.py`, `captcha.py`, `mailer.py`, `limits.py`, `cleanup.py`
- `src/stonks/quotas/` (new): `__init__.py`, `settings.py`, `service.py`
- `src/stonks/accounts/models.py`, `accounts/users.py`, `accounts/consents.py` (new), `accounts/erasure.py` (new), `accounts/data_export.py` (new), `accounts/__init__.py`
- `src/stonks/auth/passwords.py`, `auth/service.py`, `auth/policy.py`, `auth/principal.py`, `auth/errors.py`
- `src/stonks/app/services.py`, `app/lab.py`, `app/assistant.py`, `app/price_alerts.py`, `app/screen_alerts.py`, `app/universes.py`, `app/subscriptions.py` and `accounts/portfolios.py`, `accounts/subscriptions.py` (paper rules), `app/operations.py` (health check), `app/errors.py`
- `src/stonks/notify/events.py`, `notify/router.py`, `notify/smtp.py`
- `src/stonks/api/routers/auth.py`, `api/routers/account.py` (new), `api/routers/portfolios.py`, `api/routers/__init__.py`, `api/deps.py`, `api/csp.py`
- `src/stonks/config.py`, `config/default.toml`, `config/legal/terms.md`, `config/legal/privacy.md`, `config/legal/risk.md`, `src/stonks/config_overrides/catalog.py`
- `src/stonks/scheduling/jobs.py` (cleanup job registration)
- `src/stonks/cli.py`
- `pyproject.toml`, `uv.lock` (`email-validator`, `disposable-email-domains`)
- Generated: `web/openapi.json`, `web/src/app/api/generated/**`, `web/src/app/core/auth/route-permissions.gen.ts`, `docs/api/**`, `docs/mcp.md`
- Tests: `tests/unit/test_signup_*.py`, `tests/unit/test_quotas*.py`, `tests/unit/test_consents.py`, `tests/unit/test_erasure.py`, `tests/unit/test_password_policy.py`, `tests/integration/test_signup_api.py`, `tests/integration/test_account_api.py`, `tests/fakes/` additions for mailer, captcha and breach API
- Docs: `docs/security.md`, `docs/operations.md`, `docs/design/accounts-and-modes.md`, `docs/roadmap.md`, `docs/signup.md` (new operator page)

### Console lane

- `web/src/app/app.routes.ts`
- `web/src/app/pages/signup/**` (new: sign-up, check your email, confirm, waiting)
- `web/src/app/pages/password/**` (new: forgot, reset)
- `web/src/app/pages/legal/**` (new: terms, privacy, risk display)
- `web/src/app/pages/login/**` (links, `email_unverified`, `awaiting_approval`, consent step)
- `web/src/app/pages/landing/**`
- `web/src/app/pages/welcome/**`
- `web/src/app/pages/profile/**` (Your data, quotas)
- `web/src/app/pages/admin-users/**` (New sign-ups view, approve, delete)
- `web/src/app/pages/settings/system-settings.ts` and its spec (new group)
- `web/src/app/core/auth/` hand-written files only: `session.service.ts`, `session.interceptor.ts` (`consent_required`), `passwords.ts`, `consent.guard.ts` (new), and their specs
- `web/src/app/api/auth.service.ts`, `web/src/app/api/users.service.ts`, `web/src/app/api/account.service.ts` (new)
- `web/src/app/shell/nav-items.ts`, `web/src/app/shell/shell-commands.ts` (keywords, pending count)
- `tests/e2e/test_journeys_signup.py` (new), `tests/e2e/stack.py` (fake mailer wiring)
- `PRODUCT.md`, `docs/ui.md`

`docs/design/open-signup.md` stays with the design lane; build lanes only change its Status line.

## 14. Open questions

- Who writes the Terms, Privacy notice and Risk notice, and does a lawyer review them before mode `open` is used on a public address?
- How long may the security log keep client IPs of deleted accounts? `audit_log` is append only, so a limit needs a retention design for that table.
- How long must orders and fills of a deleted person's live portfolios be kept, if at all?
- Should self-service viewers get the lab with quotas, or stay paper and alerts only until an admin grants Trader?
