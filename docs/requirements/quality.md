# Stonks quality: cross-cutting requirements

Date: 2026-12-06. Baseline: branch feat/roadmap at 6edd55c6. Area QUAL: the rules every area must meet. Read only pass: no tests or servers were run. Every "existing" item cites code, a test or a config file read in the tree.

## How to read this

- ID: `REQ-QUAL-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (the code does it today, evidence cited), partial (what is missing is named), new (not built, or not found in this read).
- Every requirement is one testable sentence. Numbers marked "target" are proposed, not measured.
- This file owns a rule when two or more area files repeat it (see section 14). Area files keep their page-level cases and point here.
- Owner correction of 2026-12-06 applies: Stonks is open. Anyone who reaches it can register an account, and an admin can still create users. `PRODUCT.md:11` ("A private group ... An admin creates every account. There is no public sign-up") and `docs/roadmap.md:489` said otherwise (REQ-QUAL-MAINT-6). The product docs were corrected with these requirements on 2026-12-06 (`PRODUCT.md`, `DESIGN.md`, `docs/roadmap.md`, `docs/operations.md`). Section 4 holds what open sign-up needs.
- OWNER-BAR: "never crash, never stall, never lose data, never send a late or doubled order" (memory note of 2026-12-06 on resilience). It is principle P49 in `docs/principles.md` (PR #101).
- External sources, by key:
  - ASVS: OWASP ASVS 5.0.0 (May 2025), chapters V1 to V17, https://github.com/OWASP/ASVS/tree/v5.0.0 and https://raw.githubusercontent.com/OWASP/ASVS/v5.0.0/5.0/OWASP_Application_Security_Verification_Standard_5.0.0_en.pdf
  - NIST-63B: NIST SP 800-63B-4 final (July 2025), passwords, blocklists, rate limits, https://pages.nist.gov/800-63-4/sp800-63b.html
  - OWASP-FP: OWASP Forgot Password Cheat Sheet, https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html
  - OWASP-AUTH: OWASP Authentication Cheat Sheet, https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html
  - OWASP-ATH: OWASP Automated Threats to Web Applications (OAT-019 account creation), https://owasp.org/www-project-automated-threats-to-web-applications/
  - HIBP: Pwned Passwords range API (k-anonymity), https://haveibeenpwned.com/API/v3#PwnedPasswords
  - DEA: disposable-email-domains list, https://github.com/disposable-email-domains/disposable-email-domains
  - ALTCHA: self-hosted proof-of-work challenge, https://altcha.org/docs/
  - GDPR: Regulation (EU) 2016/679, Art. 5, 6, 12, 15, 17, 20, 25, 32, 33, https://gdpr-info.eu/
  - EDPB-RTA: EDPB Guidelines 01/2022 on the right of access, https://www.edpb.europa.eu/our-work-tools/our-documents/guidelines/guidelines-012022-data-subject-rights-right-access_en
  - EPRIV: ePrivacy Directive Art. 5(3), strictly necessary cookies need no consent, https://eur-lex.europa.eu/eli/dir/2002/58/oj
  - WCAG: WCAG 2.2, https://www.w3.org/TR/WCAG22/
  - EAA: European Accessibility Act, Directive (EU) 2019/882, applies from 28 June 2025, https://eur-lex.europa.eu/eli/dir/2019/882/oj
  - EN301549: EN 301 549 v3.2.1, https://www.etsi.org/deliver/etsi_en/301500_301599/301549/03.02.01_60/en_301549v030201p.pdf
  - CWV: Core Web Vitals (LCP 2.5 s, INP 200 ms, CLS 0.1 at p75), https://web.dev/articles/vitals
  - SRE-SLO: Google SRE workbook, Implementing SLOs, https://sre.google/workbook/implementing-slos/
  - OTEL: OpenTelemetry semantic conventions, https://opentelemetry.io/docs/specs/semconv/
  - SLSA: SLSA v1.1 build levels, https://slsa.dev/spec/v1.1/levels
  - SCORECARD: OpenSSF Scorecard, https://github.com/ossf/scorecard
  - SECTXT: RFC 9116 security.txt, https://www.rfc-editor.org/rfc/rfc9116
  - CLDR: Unicode CLDR and ECMAScript Intl, https://cldr.unicode.org/ and https://tc39.es/ecma402/
  - ISO4217: currency codes, https://www.iso.org/iso-4217-currency-codes.html
  - ESMA-SM: ESMA statement on investment recommendations on social media (ESMA70-154-2780), https://www.esma.europa.eu/sites/default/files/library/esma70-154-2780_esmas_statement_on_investment_recommendations_on_social_media.pdf
  - MIFID: MiFID II, Directive 2014/65/EU, Annex I (investment advice, portfolio management), https://eur-lex.europa.eu/eli/dir/2014/65/oj
  - AIACT: EU AI Act Art. 50 transparency, https://eur-lex.europa.eu/eli/reg/2024/1689/oj
  - DSA: Digital Services Act notice and contact point duties, https://eur-lex.europa.eu/eli/reg/2022/2065/oj

Bar for every item: never crash, never stall, never lose data, never send a late or doubled order, phone first, open to anyone who registers, and one person never sees another's data.

## 1. Resilience (RES)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-RES-1 | The API answers `/api/health/live` within 2 s of process start, before any migration check, backfill status read, scheduler start or lake scan finishes. | must | partial: startup duration is logged and tested (`tests/unit/test_app_context_startup.py:24`), but `lifespan` still calls `svc.start()` before serving (`src/stonks/api/app.py:67-77`) and no test bounds the time to first answer. | OWNER-BAR, memory note on the 10 minute restart |
| REQ-QUAL-RES-2 | Every request handler that reads a slow source (status, coverage, summaries, broker) finishes within a set bound (target 3 s) and returns the last known value with its age, or a "busy" answer, never a hang. | must | partial: some caches exist (Alpaca status cached 30 s, `docs/security.md:91`); no shared time-bound helper and no test per slow read. | OWNER-BAR |
| REQ-QUAL-RES-3 | At most one refresh of a cached slow read runs at a time, and callers waiting on it never add threads. | must | new: no single-flight helper found. | OWNER-BAR |
| REQ-QUAL-RES-4 | Every database lock wait is bounded and, on timeout, logs the waiting statement and returns a plain 503 with Retry-After. | must | partial: SQLite waits up to 10 s (`docs/capacity.md` Limits, `src/stonks/store/state.py`); the 503 with Retry-After and the logged statement are not shown by a test. | OWNER-BAR, ASVS V16.5 |
| REQ-QUAL-RES-5 | No write transaction stays open across network calls or slow file I/O. | must | partial: rule stated in the owner note; no lint or test enforces it. | OWNER-BAR |
| REQ-QUAL-RES-6 | Jobs left `queued` or `running` by a dead process are marked failed on the next start, with a plain reason. | must | existing: `src/stonks/app/jobs.py:366` `recover_interrupted`, called on start (`src/stonks/api/app.py:86-88` comment). | OWNER-BAR |
| REQ-QUAL-RES-7 | Every scheduled or background job has a time limit, and a job past it is stopped and recorded as timed out. | must | partial: one global `job_timeout_minutes = 180` (`src/stonks/scheduling/config.py:376`); no per-job limit and no test (see ops SCHED-19). | OWNER-BAR |
| REQ-QUAL-RES-8 | A failure in one block (backfill, lab, notify, assistant, streaming) never stops the API, the tick or the kill switch, and the health page names the degraded block. | must | partial: blocks run in their own threads and jobs; no fault-injection test per block. | OWNER-BAR |
| REQ-QUAL-RES-9 | Each stall or crash fix ships with a test that simulates the stall or failure and proves the app still serves. | must | partial: practice since 2026-12-06; no checklist item in `CONTRIBUTING.md` enforces it. | OWNER-BAR |
| REQ-QUAL-RES-10 | A full disk, a locked lake or a missing vendor key fails the affected job with a plain sentence and leaves no row marked running. | must | partial: `docs/runbooks/disk-full.md` exists; no test fills the disk (see ops XC-13, data STORE-12). | OWNER-BAR |
| REQ-QUAL-RES-11 | The kill switch works when the lake, the lab, the vendor and the model server are all down. | must | partial: halts live in the state store (`src/stonks/production/halts.py`); no test with every other block down (see port HALT-25). | P40 |
| REQ-QUAL-RES-12 | The console shows a plain offline or server-busy state within 10 s of losing the API, and never shows stale data as current. | must | partial: no request timeout in `web/src/app/core/http/interceptors.ts` (ux RESIL rows). | OWNER-BAR |
| REQ-QUAL-RES-13 | A restart during a tick never sends an order twice: a resumed or rerun tick reuses the stored order ids. | must | partial: covered by exec and port idempotency rows; no single crash-mid-tick test named here. | OWNER-BAR |
| REQ-QUAL-RES-14 | One user's heavy work (a lab run, an ensure, an export) can never delay another user's tick, kill switch or ticket approval by more than 1 s (target). | must | new: job pool is shared (`[api].max_concurrent_jobs` 2, `docs/capacity.md`); no per-user fairness. | OWNER-BAR, open sign-up |

## 2. Performance budgets (PERF)

Baselines below were measured on one Ryzen 9 9950X with synthetic data (`docs/capacity.md`, `tools/benchmark.py`). Cloud vCPUs are often 2x slower.

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-PERF-1 | API reads have p95 under 150 ms and p99 under 500 ms at 20 concurrent signed-in users (target). Baseline: p95 35 ms idle, 50 ms during a lab run, 4 clients. | must | partial: baseline measured once (`docs/capacity.md` "Memory and API latency", `tools/api_load.py`); not gated and not run at 20 clients. | SRE-SLO; Owner QUAL11, PERF: accepted on the owner's home PC, the benchmark warns and does not block (2026-12-06) |
| REQ-QUAL-PERF-2 | Kill switch, ticket approval and order preview have p95 under 1 s, 2 s and 2 s (paper) or 5 s (live) (targets). | must | new: no measurement. | exec MAN-19, TKT-17; Owner QUAL11, PERF: accepted on the owner's home PC, the benchmark warns and does not block (2026-12-06) |
| REQ-QUAL-PERF-3 | The console meets Core Web Vitals "good" at p75 on a mid-range phone over 4G: LCP under 2.5 s, INP under 200 ms, CLS under 0.1. | should | new: no Lighthouse or field measurement in CI. | CWV |
| REQ-QUAL-PERF-4 | The initial console bundle stays under 1 MB, and the build warns over 600 kB. | must | existing: `web/angular.json:44-48` budgets. | CWV |
| REQ-QUAL-PERF-5 | The daily tick finishes in under 5 min for 20 strategies, 50 portfolios and a 500-ticker universe (target). Baseline: 2.13 s for 20 strategies on 30 tickers; 1.33 s for 5 strategies and 20 portfolios. | must | partial: baseline in `docs/capacity.md` "Tick"; no gate and no 500-ticker run. | port TICK-21; Owner QUAL11, PERF: accepted on the owner's home PC, the benchmark warns and does not block (2026-12-06) |
| REQ-QUAL-PERF-6 | A promotion-preset lab run on 10 tickers over 500 days with 10 trials finishes in under 120 s on 4 workers (target). Baseline: 241 s on 1 process, 82 s with 4. | should | partial: baseline in `docs/capacity.md` "Lab"; no gate. | P45; Owner QUAL11, PERF: accepted on the owner's home PC, the benchmark warns and does not block (2026-12-06) |
| REQ-QUAL-PERF-7 | The backfill reports its throughput (units per hour, calls per hour) and an ETA, and never uses more than the vendor's daily call budget. | must | existing: `stonks ingest backfill status` (CLAUDE.md commands, `docs/backfill.md`), `CallBudget`. | data BF rows |
| REQ-QUAL-PERF-8 | A benchmark job runs `tools.benchmark all` on each release on the owner's home PC and warns, without blocking the release, when a budget above regresses by more than 20 % against the stored baseline. | should | new: `tools/benchmark.py` exists; no CI job. | SRE-SLO; Owner QUAL11 (2026-12-06) |
| REQ-QUAL-PERF-9 | API resident memory stays under 400 MB idle plus 50 MB per running job (target). Baseline: 245 MB idle, 293 MB with a lab run. | should | partial: measured in `docs/capacity.md`; not gated. | docs/capacity.md |
| REQ-QUAL-PERF-10 | The default test suite runs in under 15 min on the CI shards. | should | partial: about 12 min on 3 workers (CLAUDE.md); time-balanced shards `tools/ci_shards.py` (#97), 4 shards of about 9 min with a per-test cost in `tools/ci_durations.py`; no time gate. | CLAUDE.md |

## 3. Security (SEC), mapped to OWASP ASVS 5.0 level 2

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-SEC-1 | A written ASVS 5.0 level 2 checklist lists every L2 item as met, not applicable or gap, with the code or test that proves it, and is reviewed each release. | must | new: `docs/security.md` covers the controls but maps to no standard. | ASVS |
| REQ-QUAL-SEC-2 | Passwords are hashed with argon2id, are 12 to 256 characters long, and carry no composition rules. | must | existing: `src/stonks/auth/passwords.py:1,9-10,20-23`. | ASVS V6.2, NIST-63B 3.1.1.2 (8 minimum with MFA) |
| REQ-QUAL-SEC-3 | A new or changed password is checked against a breached-password list (local file or HIBP range API) and refused with the reason. | must | existing: `src/stonks/signup/password_screen.py:37` (`PasswordScreen` seam), `:50` (bundled list, offline default), `:73` (HIBP range check, k-anonymity, never blocks on a network error), `:134` (`ConfiguredScreen`, online only while `[accounts.signup] password_screen_online`, default off at `src/stonks/signup/settings.py:74`), wired at `src/stonks/app/services.py:114`; tests `tests/unit/test_signup_parts.py:56,63,80`, `tests/integration/auth/test_auth_service.py:602`. | NIST-63B 3.1.1.2, ASVS V6.2, HIBP |
| REQ-QUAL-SEC-4 | Every account has a second factor before any action beyond reading its own settings. | must | existing: mandatory TOTP with recovery codes (`src/stonks/auth/__init__.py:3`, `docs/security.md`). | ASVS V6.5 |
| REQ-QUAL-SEC-5 | Failed sign-ins are limited per account, per second factor and per client IP, each 5 in 15 min, answered with 429 and Retry-After. | must | existing: `docs/security.md:113-123`. | ASVS V6.3, NIST-63B 3.2.2 |
| REQ-QUAL-SEC-6 | Session cookies are HttpOnly, Secure, SameSite=Lax, expire after 12 h idle and 7 days absolute, and state-changing calls need the CSRF header. | must | existing: `src/stonks/api/routers/auth.py:238-247`, `config/default.toml:631-632`, `docs/security.md` CORS section. | ASVS V7 |
| REQ-QUAL-SEC-7 | Every API route declares the permission it needs, and a test fails when one does not. | must | existing: CLAUDE.md "Every API route declares the permission", `needs(...)` deps (`src/stonks/api/routers/auth.py:487`). | ASVS V8.2 |
| REQ-QUAL-SEC-8 | Every response carries a CSP with hashed inline scripts only, plus nosniff, frame DENY and a strict referrer policy, and the public proxy adds HSTS. | must | existing: `src/stonks/api/csp.py`, `tests/unit/test_api_csp.py`, `deploy/Caddyfile:13-14`. | ASVS V3.4 |
| REQ-QUAL-SEC-9 | The API answers only allowed Host names and trusts X-Forwarded-For only from listed proxies. | must | existing: `src/stonks/api/app.py:20,136`, `docs/security.md:125-131`. | ASVS V13 |
| REQ-QUAL-SEC-10 | Every request is counted against one safety ceiling of 600 a minute per credential, answered with 429 and Retry-After, to stop runaway scripts; there are no per-person quotas. | must | existing: `src/stonks/api/limits.py` `RateCeiling`, `src/stonks/api/deps.py` `_count`; `tests/integration/app/test_api_hardening.py`. | ASVS V2.4, OWASP-ATH; Owner API3, S6 (2026-12-06) |
| REQ-QUAL-SEC-11 | Secrets come only from the environment, never TOML or git, and are scrubbed from logs, job errors and API errors. | must | existing: CLAUDE.md working rules, `docs/security.md:235-237`. | ASVS V13.3, V16.2 |
| REQ-QUAL-SEC-12 | Stored broker keys and second-factor seeds are encrypted with AES-GCM under rotatable keys from `STONKS_SECRET_KEYS`. | must | existing: `src/stonks/security/crypto.py` (CLAUDE.md "security/"). | ASVS V11, V14 |
| REQ-QUAL-SEC-13 | CI runs CodeQL, pip-audit and npm audit on every PR, and a new high finding fails the build unless listed with a reason and an expiry date. | must | partial: pip-audit and npm audit run on every PR that touches code (`.github/workflows/ci.yml:303-336`, allowlists in `.github/audit/`); CodeQL runs on each push to main and nightly, not per PR, to save runners (`.github/workflows/codeql.yml`); allowlist entries carry no expiry. | ASVS V15.2, SCORECARD |
| REQ-QUAL-SEC-14 | Dependencies update weekly and security fixes arrive as soon as an advisory is published. | must | existing: `.github/dependabot.yml`. | ASVS V15.2 |
| REQ-QUAL-SEC-15 | Release images carry build provenance and an SBOM. | must | existing: `.github/workflows/release.yml:88-93`. | SLSA build L2 |
| REQ-QUAL-SEC-16 | The repo scores 7 or more on OpenSSF Scorecard, with Actions pinned by commit sha and least-privilege workflow tokens. | could | new: Scorecard not run. | SCORECARD |
| REQ-QUAL-SEC-17 | A `/.well-known/security.txt` names a contact and a disclosure policy. | should | new. | SECTXT, DSA contact point |
| REQ-QUAL-SEC-18 | User-supplied CSV, uploads and exports are size-capped, parsed without code execution, and exported cells are escaped against formula injection. | must | partial: import size caps exist (univ summary); escaping is new (api LIST-10, books TAX-25). | ASVS V5, V1.2 |
| REQ-QUAL-SEC-19 | Security events (sign-in, failed sign-in, 2FA change, token use, role change, sign-up, deletion, admin actions) write `audit_log` rows that cannot be edited or deleted through the app. | must | partial: list in `docs/security.md:239-241`; sign-up and deletion rows are new; append-only by convention, no trigger on `audit_log`. | ASVS V16.3, V16.4 |
| REQ-QUAL-SEC-20 | Loopback open reads are off on every server profile, and startup refuses `open_reads_on_loopback` when the bind address is not loopback. | must | partial: off by default (`docs/security.md:133-135`); the refusal is new. | ASVS V13.2 |
| REQ-QUAL-SEC-21 | The shared `STONKS_API_TOKEN` stops working at the next release (REQ-ACCT-TOK-10). | must | partial: deprecated with a warning header now (REQ-ACCT-TOK-10, `src/stonks/api/deps.py` `LEGACY_WARNING`); removed at the next release. | ASVS V6.3, open sign-up; Owner ACCT3 (2026-12-06) |
| REQ-QUAL-SEC-22 | A yearly external penetration test or ASVS review is filed before public sign-up opens, and again each year. | could | new. | ASVS; Owner S8: nothing is public (2026-12-06) |

## 4. Open sign-up and account lifecycle (OPEN)

Owner correction: anyone who reaches Stonks can register. These rows are platform rules; the accounts area (acct) owns the screens.

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-OPEN-1 | A visitor can create an account from the sign-in page with email, display name and password, with no admin step. | must | new: only `POST /api/auth/users` with `USERS_MANAGE` exists (`src/stonks/api/routers/auth.py:482-490`); `/login` is the only public route (`:263`). | Owner correction |
| REQ-QUAL-OPEN-2 | An admin can still create users from the CLI and console. | must | existing: `src/stonks/api/routers/auth.py:482`, `stonks users create` (CLAUDE.md). | Owner correction |
| REQ-QUAL-OPEN-3 | A new self-registered account can do nothing beyond its own settings until its email is verified by a single-use link that expires in 24 h. | must | new. | ASVS V6.4, OWASP-AUTH |
| REQ-QUAL-OPEN-4 | The sign-up answer is the same whether or not the email is already registered, and an existing owner gets a notice email instead. | must | new. | ASVS V6.3 (no account enumeration) |
| REQ-QUAL-OPEN-5 | A self-registered account starts as `trader` (paper, lab and screens at once), real money stays locked until REQ-ACCT-REG-5 and the admin grant (REQ-ACCT-REG-20) pass, and only an admin can change its role. | must | existing: `src/stonks/signup/settings.py`, `src/stonks/accounts/real_money.py`, `tests/integration/signup/test_signup_decisions.py`, `tests/integration/accounts/test_real_money.py`. | ASVS V8.2, least privilege, univ Open question 8; Owner S1, S2, QUAL4 (2026-12-06) |
| REQ-QUAL-OPEN-6 | A self-registered account must enrol a second factor before following any strategy, connecting a broker, creating an API token or running a lab job. | must | partial: 2FA is mandatory at sign-in for all accounts (REQ-QUAL-SEC-4); the gate order for a new self-registered user is new. | ASVS V6.5 |
| REQ-QUAL-OPEN-7 | Any action that can move real money (auto mode, live stage, live order, broker connect) needs a second factor checked in the last 10 minutes. | must | existing: step-up list in `docs/security.md:95-97`; strategy promote is a gap (strat SEC-3). | ASVS V6.3, V8.3 |
| REQ-QUAL-OPEN-8 | Retired 2026-12-06: sign-up rate limits are off; the install is reachable only over Tailscale. Was: Sign-up is limited per IP (target 5 an hour) and per email domain, answered with 429 and Retry-After. | goal | new. | OWASP-ATH OAT-019, NIST-63B 3.2.2; Owner S7 (2026-12-06) |
| REQ-QUAL-OPEN-9 | Retired 2026-12-06: no bot challenge is needed on an install reachable only over Tailscale by the family. Was: Sign-up shows a bot challenge that runs on the Stonks server (proof of work) and sends no personal data to a third party. | goal | new. | OWASP-ATH, ALTCHA, GDPR Art. 25; Owner S7, S8 (2026-12-06) |
| REQ-QUAL-OPEN-10 | Retired 2026-12-06: the disposable-email block is off. Was: Sign-up refuses addresses on a disposable-email domain list that updates at least monthly, and an admin can add allow or deny domains. | goal | new. | DEA; Owner S7 (2026-12-06) |
| REQ-QUAL-OPEN-11 | Sign-up needs a ticked acceptance of the terms, the privacy notice and a risk disclaimer ("not financial advice, you can lose money, past results do not predict future ones"), and the accepted versions and time are stored per user. | must | new. | GDPR Art. 7 and 13, ESMA-SM, MIFID |
| REQ-QUAL-OPEN-12 | When the terms or disclaimer change, each user must accept the new version at next sign-in before any trading action. | must | new. | GDPR Art. 7 |
| REQ-QUAL-OPEN-13 | A user who forgot the password can request a reset link by email; the answer is the same for known and unknown emails, the token is single use, expires in 30 min, is stored hashed, and the reset ends every session. | must | new: only admin reset exists (`src/stonks/api/routers/auth.py:526-527`). | OWASP-FP, ASVS V6.4 |
| REQ-QUAL-OPEN-14 | A password reset never bypasses the second factor: the user still needs a TOTP or recovery code after the reset. | must | new. | OWASP-FP, ASVS V6.4 |
| REQ-QUAL-OPEN-15 | A user can delete their own account after step-up; deletion stops trading on their portfolios first, cancels open paper orders, revokes tokens, sessions, devices and Telegram links, and erases personal data within 30 days. | must | new. | GDPR Art. 17 |
| REQ-QUAL-OPEN-16 | Account deletion is refused, with the reason, while a live portfolio holds positions or working orders at a broker. | must | new. | OWNER-BAR, GDPR Art. 17(3) |
| REQ-QUAL-OPEN-17 | A user can download all their personal data (profile, portfolios, orders, fills, journal, alerts, drafts, audit rows about them) as a machine-readable archive within 30 days of asking. | must | new: per-object CSV exports exist (`src/stonks/api/routers/exports.py`), no full archive. | GDPR Art. 15, 20, EDPB-RTA |
| REQ-QUAL-OPEN-18 | One user can never read, list, change or infer another user's portfolios, orders, drafts, universes, screens, alerts, jobs, lab results, imports, notifications or chats, and the API answers 404. | must | partial: GET sweep test for portfolio data (`tests/integration/app/test_api_auth.py`, `docs/security.md:86-93`); universes, screens, ledger hypotheses and stream tickers are shared today (univ OPEN-5, lab ROLE-9, adv STREAM-21). | ASVS V8.2, GDPR Art. 32 |
| REQ-QUAL-OPEN-19 | Retired 2026-12-06: no per-person quotas on the family install; only the global vendor budget and the API safety ceiling apply. Was: Each user has quotas, set in settings with these defaults (target): 2 running lab jobs and 20 a day, 200 vendor calls a day from on-demand fetches, 50 price alerts, 20 screen alerts, 20 universes, 20 portfolios, 50 assistant turns a day; a request over quota gets 429 with a plain reason. | goal | new: only saved screens (100) and import sizes are capped (univ summary). | open sign-up, univ OPEN-2 to OPEN-4, acct quota rows; Owner S6, QUAL5 (2026-12-06) |
| REQ-QUAL-OPEN-20 | On-demand vendor calls by users draw from the one global daily EODHD budget, with no per-person share, and never touch the reserve the tick and backfill need. | must | existing: `src/stonks/ingest/vendor_budget.py` (`[ensure.vendor_budget]`, reserve for the tick and backfill), `tests/unit/test_vendor_budget.py`. | data ENS-9, univ OPEN-4; Owner S6, QUAL5 (2026-12-06) |
| REQ-QUAL-OPEN-21 | An admin can set sign-up to Open, Approval or Closed from the console and CLI, the change is audited with a reason, and an upgraded install starts in Open when HTTPS and email work and in Approval otherwise (REQ-ACCT-REG-13). | must | existing: `src/stonks/config_overrides/catalog.py` (`accounts.signup.mode`, console System settings and `stonks settings set`), `src/stonks/signup/settings.py`, `tests/integration/signup/test_signup_decisions.py`. | Owner correction; Owner S5, QUAL6 (2026-12-06) |
| REQ-QUAL-OPEN-22 | An admin can disable an account, which ends its sessions and tokens at once and stops its follows and alerts. | must | partial: disable exists (`stonks users disable`); token revocation on disable is a gap (api AUTH-17), queued alerts still send (notif DELIV-11). | ASVS V7.4 |
| REQ-QUAL-OPEN-23 | Accounts not verified within 7 days are removed, and accounts dormant for 24 months get a warning and are deleted 30 days later unless they sign in. | should | existing: unconfirmed accounts after 7 days (`signup/cleanup.py`); dormant accounts warned after 24 months and erased 30 days later (`src/stonks/retention/rules/dormant.py`, state migration 088); `tests/integration/test_retention.py::test_a_dormant_account_is_warned_then_erased_after_30_days`. | GDPR Art. 5(1)(e); Owner QUAL8: 24 months with a warning first (2026-12-06) |
| REQ-QUAL-OPEN-24 | Admins see other users' totals only, never their positions, orders, tokens or notifications. | must | partial: rule in memory "admin totals only"; no REST and MCP test (api AUTH-18). | GDPR Art. 25 |
| REQ-QUAL-OPEN-25 | The shared starter strategies and the shared registry are readable by every user, and any text a user writes into a shared object is shown as theirs and warned about before it becomes shared. | should | new: strat SEC-6. | GDPR Art. 25 |
| REQ-QUAL-OPEN-26 | Sign-up, verification and reset emails come from a configured SMTP sender with SPF, DKIM and DMARC set, and sign-up is refused with a plain message when SMTP is not configured. | must | partial: SMTP settings exist (`src/stonks/notify/settings.py:8,59-66`); the guard is new. | OWASP-AUTH |

## 5. Privacy and data retention (PRIV)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-PRIV-1 | A privacy notice lists what personal data Stonks keeps, why, the legal basis, retention, processors (email, push, Telegram, broker, vendor) and how to use each right, and names the owner as data controller with a contact email read from a setting, never from the repository. | must | new. | GDPR Art. 12 to 14; Owner QUAL9 (2026-12-06) |
| REQ-QUAL-PRIV-2 | A written retention table names each personal-data table, how long it is kept and what removes it (audit log and trade and tax records 10 years, logs 90 days, dormant accounts 24 months with a warning first), and a scheduled job applies it. | must | existing: the retention table `docs/retention.md`, one rule per row in `src/stonks/retention/rules/`, applied by the daily `retention` job; `tests/integration/test_retention.py::test_every_rule_is_in_the_written_retention_table`. | GDPR Art. 5(1)(e); Owner QUAL8, ACCT11 (2026-12-06) |
| REQ-QUAL-PRIV-3 | Trade, order and tax records are kept as long as the retention table says (default 7 years) even after account deletion, held under a pseudonymous id. | must | new: exec ORD-11, acct AUD-8. | GDPR Art. 17(3)(b) |
| REQ-QUAL-PRIV-4 | Backups older than the retention window are pruned, and a deletion request is replayed after any restore. | must | partial: backup pruning exists; replay after restore is new (acct OPS-8). | GDPR Art. 17 |
| REQ-QUAL-PRIV-5 | Logs hold no email, password, token, account number or amounts beyond ids, and logs are kept no longer than 90 days. | must | partial: secret scrubbing exists (`docs/security.md:235-237`); personal data and log age are not enforced (api OPS-9). | GDPR Art. 5(1)(c), ASVS V16.2; Owner QUAL8: logs 90 days (2026-12-06) |
| REQ-QUAL-PRIV-6 | Stonks sets only strictly necessary cookies and needs no cookie banner. | must | existing: session and CSRF cookies only (`src/stonks/api/routers/auth.py:238-247`); no analytics found. | EPRIV |
| REQ-QUAL-PRIV-7 | The console loads no third-party script, font or tracker. | must | existing: CSP allows own origin only (`docs/security.md:141-147`). | GDPR Art. 25 |
| REQ-QUAL-PRIV-8 | A personal-data breach runbook names who decides, how affected users are told, and the 72 hour notice to the authority. | should | new: no breach runbook in `docs/runbooks/`. | GDPR Art. 33, 34 |
| REQ-QUAL-PRIV-9 | Push, Telegram and email texts carry no amounts or holdings unless the user opts in. | must | partial: notif TRADE-7. | GDPR Art. 25 |
| REQ-QUAL-PRIV-10 | The assistant sends prompts only to the configured model endpoint and keeps chats only as long as the retention table says. | must | partial: local model by default (`docs/security.md:218`); chat retention is new. | GDPR Art. 5, AIACT |

## 6. Accessibility (A11Y), WCAG 2.2 AA

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-A11Y-1 | Every console page passes axe-core with no violation on desktop and phone viewports in the e2e suite, with no accepted exceptions. | must | existing: `tests/e2e/conftest.py:289-312`, `KNOWN_AXE` empty at `:81`. Not every page is visited (books X-2). | WCAG, EN301549 |
| REQ-QUAL-A11Y-2 | The axe run includes the WCAG 2.2 tags (`wcag22aa`), including target size. | must | partial: axe runs with defaults (`tests/e2e/conftest.py:315-319`); 2.2 tags not set. | WCAG 2.5.8 |
| REQ-QUAL-A11Y-3 | Every page is used end to end by keyboard alone in an e2e test: visible focus, no trap, logical order, and focus not hidden by sticky bars. | must | partial: no keyboard-only journey found. | WCAG 2.1.1, 2.4.7, 2.4.11 |
| REQ-QUAL-A11Y-4 | Every chart has a text alternative with its key numbers, and no meaning is carried by colour alone (gain and loss also use sign and words). | must | partial: lab UI-11, strat UI-12. | WCAG 1.1.1, 1.4.1 |
| REQ-QUAL-A11Y-5 | Touch targets are at least 44 by 44 px, and no action is hover-only. | must | partial: stated in `PRODUCT.md`; no size test (lab UI-2, adv XC-3). | WCAG 2.5.8, PRODUCT.md |
| REQ-QUAL-A11Y-6 | Live updates (fills tape, halts, job progress) are announced through polite live regions, and a halt through an assertive one. | should | new. | WCAG 4.1.3 |
| REQ-QUAL-A11Y-7 | Sign-up, sign-in, 2FA and reset use no cognitive test: paste is allowed, password managers work, and the bot challenge needs no puzzle. | must | new. | WCAG 3.3.8 |
| REQ-QUAL-A11Y-8 | Drag actions have a single-pointer alternative, and nothing asks the user to re-enter data given earlier in the same flow. | should | new. | WCAG 2.5.7, 3.3.7 |
| REQ-QUAL-A11Y-9 | An accessibility statement lists conformance, known gaps and a contact. | should | new. | EAA, EN301549 |
| REQ-QUAL-A11Y-10 | Pages work at 200 % zoom and 320 px width with no sideways page scroll. | must | partial: phone e2e asserts no sideways scroll (`tests/e2e/conftest.py:294-298`); zoom not tested. | WCAG 1.4.4, 1.4.10 |

## 7. Internationalisation (I18N)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-I18N-1 | Each portfolio has a base currency (ISO 4217 code), and every amount shows its currency. | must | existing: `src/stonks/store/migrations_sqlite/010_accounts.sql:45` `base_currency`. Display check per page is partial. | ISO4217 |
| REQ-QUAL-I18N-2 | Amounts in another currency convert with the FX rate known at the time, and a missing rate is shown as missing, never as 1.0. | must | partial: `fx/` and `stonks ingest fx`; port CON-19, exec SAFE-14. | P12 |
| REQ-QUAL-I18N-3 | Each user has a time zone, stored as an IANA name, and every time shown is in it with the zone named; exchange session times show in the exchange zone too. | must | partial: `users.timezone` default `UTC` (`src/stonks/accounts/users.py:53`); sign-up must set it from the browser; univ CAL-19, notif TG-9. | CLDR |
| REQ-QUAL-I18N-4 | Numbers, dates and currencies are formatted by one service with the user's locale (for example `1.234,56 €` for de-DE), and machine exports use a fixed format (dot decimal, ISO 8601 UTC). | should | partial: one format service (`web/src/app/core/format/format.service.ts`); locale choice per user is new. | CLDR |
| REQ-QUAL-I18N-5 | All stored timestamps are UTC with an offset, and no code calls a naive local "now" (the `Clock` seam only). | must | partial: `Clock` seam in `core/` (CLAUDE.md); no lint rule. | CLAUDE.md |
| REQ-QUAL-I18N-6 | The console text sits in one message catalogue so a second language can be added without code changes. | should | partial: one catalogue keyed by the English text (`web/src/app/core/i18n/el.json`, `translate.ts`, the `t` pipe), used by every page. `web/scripts/check-i18n.mjs` (in `npm run lint`) fails on English between tags or in a read attribute (aria-label, title, placeholder, alt) that is not marked, with a small allowlist for brands, tickers and code words. Gaps: English built in TypeScript is found only when it is marked, and a third language needs a line in `language.ts`. Tests: `web/src/app/core/i18n/translate.spec.ts`, `web/scripts/check-i18n.test.mjs`. | CLDR; Owner QUAL10: needed for Greek (2026-12-06) |
| REQ-QUAL-I18N-7 | Tax reports support the user's jurisdiction or say plainly that it is not supported. | must | partial: us, eu and uk only (books summary). | docs/tax.md |
| REQ-QUAL-I18N-8 | Sign-up accepts any Unicode name and internationalised email address. | should | new. | NIST-63B 3.1.1.2 |
| REQ-QUAL-I18N-9 | The console is offered in English and Greek: each person picks a language in the profile (default from the browser), every console string, plain error sentence and notification template has a Greek text, and a CI check fails when a catalogue key has no Greek text. | should | partial: the Language switch in Profile, Display (`web/src/app/pages/profile/profile-display.ts`, `core/i18n/language.service.ts`, default from the browser), and from every page: English or Ελληνικά in the account menu (`shell/account-menu.ts`), Switch to Greek or English in the command palette (`shell/shell-commands.ts`), and an EN / ΕΛ switch on the signed-out pages (`core/i18n/language-switch.ts` on landing, sign-in and the public sheet). Switching re-renders in place with no reload. After sign-in on a new device, pages are built only once the account language and its text are in place (`core/auth/auth.guards.ts`, ACHAT-E2E-57). The choice is kept on the account (`users.language`, `PUT /api/auth/me/language`, `language` in `GET /api/auth/me`) and on the browser for signed-out pages; the account's language wins after sign-in. weekday and month words in the console language (`wordLocale` in `core/format/format.ts`), Greek for every console page (about 7,600 marked texts, including the Assistant page, its starter questions and the top rail), loaded as its own chunk only when the console speaks Greek, and the CI check (`web/scripts/check-i18n.mjs` in `npm run lint`) that fails on a marked text with no Greek and on unmarked template text. Tests: `web/src/app/core/i18n/translate.spec.ts`, `language.service.spec.ts`, `language-switch.spec.ts`, `shell/account-menu.spec.ts`, `shell/shell-commands.spec.ts`, `web/scripts/check-i18n.test.mjs`, the Greek cases in `pages/assistant/assistant.page.spec.ts` and `shared/ui/session-strip.spec.ts`, `tests/integration/app/test_api_auth.py` (console language), `tests/e2e/test_journeys_language.py`. Gaps: the API's plain error sentences and the notification templates are English only (shown in Greek only where the same sentence is in the catalogue). | Owner QUAL10 (2026-12-06) |

## 8. Observability (OBS)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-OBS-1 | Every log line is structured JSON from `stonks.logging.get_logger` and carries `run_id` or `tick_id` for cross-block work. | must | existing: `src/stonks/logging.py:18-40`, CLAUDE.md conventions. | OTEL |
| REQ-QUAL-OBS-2 | Every API request logs method, route template, status, duration and a request id that is returned in a response header. | should | new: no request-id header found. | OTEL, ASVS V16.2 |
| REQ-QUAL-OBS-3 | A Prometheus `/metrics` endpoint exposes job, scheduler, tick and backfill metrics behind a scrape token or loopback. | must | existing: `src/stonks/api/routers/schedule.py:27`, `src/stonks/scheduling/metrics.py`. | SRE-SLO |
| REQ-QUAL-OBS-4 | Metrics include the four golden signals per route group: rate, errors, p50 and p95 latency, and saturation (job queue, lock waits). | should | partial: job metrics exist; per-route latency is new. | SRE-SLO |
| REQ-QUAL-OBS-5 | Liveness and readiness probes exist, and readiness fails only on what blocks serving. | must | existing: `src/stonks/api/routers/schedule.py:62,73`; Dockerfile healthcheck (`docs/deploy.md:53`). | OTEL |
| REQ-QUAL-OBS-6 | The health report includes scheduler heartbeat, backup age, disk free, vendor budget left, sign-up rate and failed sign-in rate. | must | partial: ops HLT-14, BAK-23; sign-up rates are new. | SRE-SLO |
| REQ-QUAL-OBS-7 | A spike in sign-ups, failed sign-ins or 429s alerts every admin within 5 min. | should | new. | OWASP-ATH |
| REQ-QUAL-OBS-8 | SLOs for availability (99.5 % in market hours), tick on time and alert delivery are written down and reported weekly. | should | new: ops PERF-6. | SRE-SLO |

## 9. Testability (TEST)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-TEST-1 | Every change starts with a failing unit test, and every new component ships with unit tests. | must | existing: CLAUDE.md working rules. | P48 |
| REQ-QUAL-TEST-2 | The default test run makes no network call except loopback. | must | existing: CLAUDE.md commands ("sockets reach loopback only"). | P48 |
| REQ-QUAL-TEST-3 | Live vendor and broker tests run only under `@pytest.mark.live` with `STONKS_RUN_LIVE_TESTS=1`. | must | existing: CLAUDE.md working rules. | CLAUDE.md |
| REQ-QUAL-TEST-4 | Invariants (cash never negative, rules never add exposure, idempotent orders) have Hypothesis property tests. | must | existing: `tests/property/` (ledger, fills, order state, IBKR, options, live rules). | P48 |
| REQ-QUAL-TEST-5 | Coverage floors per package fail CI when coverage drops, and floors only move up. | must | existing: `tools/coverage_gate.py:6-7,56-63`, `.github/workflows/ci.yml:186-188`. | P48 |
| REQ-QUAL-TEST-6 | Mutation testing runs weekly on money paths, and a surviving mutant in P&L, sizing, halts or order building opens an issue. | should | partial: weekly run (`.github/workflows/mutation.yml:10`); issue on survivors is new. | P48 |
| REQ-QUAL-TEST-7 | The e2e suite covers every console journey, including sign-up, email verification, reset, deletion and export, on desktop and phone. | must | partial: e2e journeys exist (`docs/testing.md:72-97`, `.github/workflows/e2e.yml`); the open sign-up journeys are new. | Owner correction |
| REQ-QUAL-TEST-8 | A cross-user test walks every GET and write route as one user against another user's rows, and fails on any leak, for REST and MCP. | must | partial: GET sweep exists (`tests/integration/app/test_api_auth.py`); writes and MCP are new. | ASVS V8 |
| REQ-QUAL-TEST-9 | Pyright fails CI on any error not in the baseline, and the baseline only shrinks. | must | existing: `tools/pyright_gate.py`, `tools/pyright-baseline.json`, `.github/workflows/ci.yml:92-93`. | CLAUDE.md |
| REQ-QUAL-TEST-10 | Fault-injection tests cover a locked lake, a slow state DB, a full disk, a vendor 401 and 402, a broker timeout and a dead model server. | must | partial: some exist per area; no shared fault harness. | OWNER-BAR |
| REQ-QUAL-TEST-11 | Every flaky test is quarantined within a day with an issue, and the quarantine list is empty at release. | should | new. | docs/testing.md |

## 10. Maintainability (MAINT)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-MAINT-1 | A new strategy, rule, test, tuner, objective, constructor, factor or source is one new module found by a registry, with no central list edited. | must | existing: CLAUDE.md "Registries, not lists". API router list is still by hand (api CORE-11). | P43, P44 |
| REQ-QUAL-MAINT-2 | Third-party libraries sit behind a seam, and `core/` imports no vendor library. | must | existing: CLAUDE.md working rules. A lint test is not named here. | P47 |
| REQ-QUAL-MAINT-3 | Ruff lint and format pass on every PR, and the console lint, format and generated API client check pass. | must | existing: `.github/workflows/ci.yml:85-88,266-271`. | CLAUDE.md |
| REQ-QUAL-MAINT-4 | Generated docs (`docs/api/*`, `docs/mcp.md`) fail CI when stale. | must | existing: `.github/workflows/docs.yml:29-34`. | memory "docs always current" |
| REQ-QUAL-MAINT-5 | After each merge the roadmap, handbook and deck artifacts match the app. | should | partial: owner rule in memory; manual. | memory "docs always current" |
| REQ-QUAL-MAINT-6 | No doc, page or prompt says Stonks is private, invite-only or admin-created only; a CI text check fails on those phrases outside the history. | must | partial: `PRODUCT.md`, `DESIGN.md`, `docs/roadmap.md` and `docs/operations.md` were corrected on 2026-12-06. The CI text check is not built, and the console still says "No public sign-up" (`web/src/app/pages/login/login.page.html:370`, `web/src/app/pages/landing/landing.page.html:79`) until sign-up exists (REQ-ACCT-REG-1). | Owner correction; Intent review |
| REQ-QUAL-MAINT-7 | Docs use plain short English, one topic per page, no em dashes, and a check fails on an em dash. | should | partial: CLAUDE.md docs rule; no check found. | CLAUDE.md |
| REQ-QUAL-MAINT-8 | Each lake and state migration takes the next number and is tested on a copy of the previous release's data. | must | partial: numbered migrations (CLAUDE.md Schemas); upgrade test on real-shape data is new. | CLAUDE.md |
| REQ-QUAL-MAINT-9 | The "never stall" bar becomes principle P49 with its enforcement line, and areas cite it. | should | existing: `docs/principles.md` P49 (PR #101). | Owner P49 (2026-12-06) |

## 11. Portability and public reachability (PORT)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-PORT-1 | Stonks runs from one Compose file on any Linux host and from a checkout on a Windows PC, with the same config. | should | existing: `deploy/compose.yaml`, `docs/deploy.md:434,591`. | docs/deploy.md; Owner S8, QUAL7: Docker path drops to should (2026-12-06) |
| REQ-QUAL-PORT-2 | CI builds and smoke-tests the image, validates Compose, shellchecks scripts and validates Terraform. | should | existing: `.github/workflows/ci.yml:320-380` (main, and pull requests that touch the image or deploy files). | docs/deploy.md; Owner S8, QUAL7: Docker path drops to should (2026-12-06) |
| REQ-QUAL-PORT-3 | Public mode serves HTTPS on a domain with an automatic certificate and HSTS, with only ports 80 and 443 open. | should | existing: `docs/deploy.md:582-589`, `deploy/Caddyfile:13-14`. | ASVS V12; Owner S8: nothing public (2026-12-06) |
| REQ-QUAL-PORT-4 | Sign-up can be set to Open only when HTTPS and a configured SMTP sender work, and startup moves it to Approval otherwise; no bot challenge or sign-up rate limit is needed on the Tailscale-only install. | must | existing: `effective_mode` in `src/stonks/signup/settings.py` (Open without HTTPS or email works as Approval); captcha and rate limits off in `config/default.toml`; `tests/integration/signup/test_signup_decisions.py`. | Owner correction, ASVS V13; Owner S5, S7, S8 (2026-12-06) |
| REQ-QUAL-PORT-5 | The home PC install has an off-machine backup to an encrypted cloud bucket (B2 or R2), a restore test each month, and a recovery target (RPO 24 h, RTO 4 h). | must | existing: `[backup.offsite]` with the `offsite_backup` and `restore_drill` jobs (`src/stonks/ops/offsite/service.py`), targets in `docs/operations.md`; `tests/integration/test_ops_offsite.py` | ops BAK-13, BAK-17; Owner OPS2 (2026-12-06) |
| REQ-QUAL-PORT-6 | Retired 2026-12-06: there is no public install to put behind a proxy. Was: A public install sits behind a reverse proxy or CDN that limits request rate and body size before the app. | goal | partial: Caddy proxies (`deploy/Caddyfile`); no rate or body limit set there. | OWASP-ATH; Owner S8 (2026-12-06) |
| REQ-QUAL-PORT-7 | The install is the owner's home PC, reached by the family only over Tailscale with nothing public, and it stays awake and on power backup in market hours. | must | new: today it binds 127.0.0.1:8001 (ops summary). | docs/deploy.md:511-530; Owner S8, QUAL7 (2026-12-06) |
| REQ-QUAL-PORT-8 | Python 3.12 and 3.13 are both tested, and the lock file is used for every install. | must | existing: `.github/workflows/python-3-12.yml` (push to main and nightly), `uv sync --locked`. | CLAUDE.md |
| REQ-QUAL-PORT-9 | The documented sizes are rechecked before public sign-up opens, for the expected number of users. | should | partial: sizes for 1, 5 and 20 traders (`docs/capacity.md` "Recommended sizes"); open sign-up has no user cap. | docs/capacity.md; Owner S8: sizes for the family install (2026-12-06) |

## 12. Compliance framing (COMP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-COMP-1 | Every page that shows a strategy, signal, backtest or result carries a short "not financial advice, past results do not predict future ones, you can lose money" line, kept in one copy deck. | must | partial: the assistant prompt says it (`src/stonks/assistant/prompt.py:45`); no console-wide line. | ESMA-SM, MIFID |
| REQ-QUAL-COMP-2 | Backtest and paper results are always labelled as simulated, apart from live results. | must | partial: PAPER and LIVE stamps (adv IMON-9, notif ROUTE-11); books INT-1. | ESMA-SM |
| REQ-QUAL-COMP-3 | Brokers are reached only through their official public APIs within their terms, or by user CSV import, and routes a broker's terms forbid are refused. | must | existing: `src/stonks/connections/route_policy.py`, memory "Brokers: public API only". | Broker terms |
| REQ-QUAL-COMP-4 | Market data shown to users respects the vendor licence: the owner's decision is recorded that the owner's own EODHD key serves the family install, used only within the family, and the console shows the data source. | should | new. | EODHD terms (Open question 3); Owner S4, QUAL3 (2026-12-06) |
| REQ-QUAL-COMP-5 | The assistant states it is AI on the first screen and never places orders. | must | partial: drafts only (CLAUDE.md "assistant/"); first-screen line is CHAT-CONV-7. | AIACT Art. 50 |
| REQ-QUAL-COMP-6 | One user's strategy may be followed in another user's portfolio in any mode, auto included, because the owner confirmed the legal check (S3); the follow dialog names the author and shows the risk disclosure. | must | new: `default_book.py` subscribes `pf_default` in auto (strat summary), and follows across users are allowed. | MIFID Annex I, Open question 2; Owner S3, QUAL2 (2026-12-06) |
| REQ-QUAL-COMP-7 | Terms of use, privacy notice, risk disclaimer and a contact page are reachable without signing in, and the contact address comes from the same setting as REQ-QUAL-PRIV-1. | must | new. | GDPR Art. 13, DSA; Owner QUAL9 (2026-12-06) |
| REQ-QUAL-COMP-8 | Tax CSVs say they are an aid, not a filing, and name the rules they used. | must | partial: `docs/tax.md`. | books TAX rows |

## 13. Interactions with other areas (XA)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-XA-1 | Retired 2026-12-06: there are no per-person quotas to share; the API safety ceiling and size caps are settings. Was: Every area's quota and rate-limit rows read their numbers from REQ-QUAL-OPEN-19 settings, not their own constants. | goal | new. | P44; Owner S6 (2026-12-06) |
| REQ-QUAL-XA-2 | Account deletion (OPEN-15) calls each area's erase hook (notify, assistant, journal, universes, screens, imports, connections), found by a registry. | must | new. | P43 |
| REQ-QUAL-XA-3 | Data export (OPEN-17) calls each area's export hook, found by a registry. | must | new. | P43 |
| REQ-QUAL-XA-4 | A disabled or deleted user stops receiving every notification channel, including messages already queued. | must | partial: notif DELIV-11. | GDPR Art. 17 |

## 14. Rules lifted from the area files

These rules appeared in two or more area files. This file now owns them; areas keep page cases.

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-QUAL-LIFT-1 | Every page and API read has distinct loading, empty, first-use, stale (with as-of time and reason) and error states, and an empty lake never yields a 500. | must | partial: ux STATE, api CORE-18, CORE-19, strat STATE, port UX-12. | OWNER-BAR |
| REQ-QUAL-LIFT-2 | Every human change to status, risk, orders, settings, data or backups writes an `audit_log` row with actor and reason. | must | partial: data ING-15, ops BAK-20, books X-8, strat AUD-1, adv XC-2. | P41 |
| REQ-QUAL-LIFT-3 | No JSON answer holds NaN or Infinity; non-finite numbers become null. | must | new: api CORE-15. | ASVS V1 |
| REQ-QUAL-LIFT-4 | Writes during the DuckDB single-writer lock wait for the writer lane or answer 503 with Retry-After, never a lock error. | must | partial: api WRITE-10, books FAIL-1. | CLAUDE.md DuckDB limits |
| REQ-QUAL-LIFT-5 | Every action that changes another person's view (halt, approval, follow) shows in their open console within 30 s. | should | partial | Halts, tickets and suggested orders: pushed over `GET /api/console/events` and polled every 30 s while it is down (REQ-UX-SHELL-15). Follows are not pushed yet
| REQ-QUAL-LIFT-6 | Every page meets the phone rules: one column at 360 to 430 px, collapsing nav under 768 px, 44 px targets, no hover-only action. | must | partial: see A11Y-5, A11Y-10. | PRODUCT.md |
| REQ-QUAL-LIFT-7 | Items cite "OWNER-BAR" or P-numbers that exist; P49 is not cited until it is added. | must | partial: fixed in data, strat, adv, ops, api. | docs/principles.md |

## Conflicts resolved

- Private versus open: `PRODUCT.md:11`, `docs/roadmap.md:489`, `docs/operations.md:47` and memory notes ("private invited use") said invite only. The owner correction of 2026-12-06 wins. OPEN-1 adds self sign-up, OPEN-2 keeps admin create, and MAINT-6 rewrites the docs.
- Password length: NIST-63B asks 15 for single-factor passwords and allows 8 with MFA. Stonks has mandatory 2FA, so the current 12 minimum stays (SEC-2), and the breached-password check is added (SEC-3).
- Bot protection versus privacy: hosted CAPTCHAs (reCAPTCHA, Turnstile) send visitor data to a third party and add a cognitive test. OPEN-9 picked a self-hosted proof-of-work challenge; the owner then dropped the challenge for the Tailscale-only install (S7, S8).
- Erasure versus records: GDPR Art. 17 against keeping trade and audit records. Resolved with pseudonymous ids and a retention table (PRIV-2, PRIV-3), as acct AUD-8 does.
- Deletion versus open positions: deletion is refused while a live broker position or working order exists (OPEN-16), so erasure never strands real money.
- Shared starter and registry versus per-user isolation: the registry stays shared (governance needs one list), but user text in shared objects is warned about (OPEN-25). Universes and screens become private by default (univ SET-23).
- Public mode relies on a long `STONKS_API_TOKEN` (`docs/deploy.md:589`). With open sign-up the shared admin token is refused (SEC-21).
- Several areas set their own quota numbers (acct, univ, strat). The owner removed per-person quotas (S6), so OPEN-19 and XA-1 are retired.

## Out of scope

- Billing, plans and payments. Sign-up is free; a paid tier is not asked for.
- Social sign-in (Google, Apple) and passkeys as the only factor. Passkeys could later add to TOTP.
- Formal certification (ISO 27001, SOC 2) and becoming a regulated investment firm. The owner confirmed the legal check (S3).
- High availability and multiple API processes (`docs/capacity.md` Limits).
- Languages other than English and Greek (QUAL10).
- Area-specific page rows already owned by the area files.
