# Security checklist (OWASP ASVS 5.0, level 2)

Every level 1 and level 2 item of the [OWASP Application Security Verification Standard](https://owasp.org/www-project-application-security-verification-standard/) 5.0.0, checked against Stonks. The questions are short versions in our own words. The standard has the full text.

Last review: after release 1.0.0 on 2026-12-13.

| Status | Items | Meaning |
| --- | --- | --- |
| met | 154 | the code or test named proves it |
| gap | 54 | not there yet, or only partly. The row says what is missing |
| n/a | 45 | Stonks has no such part. The row says why |

This is our own review, not an outside audit. A gap is a fact to plan from, not a promise of a date.

## Keeping it current

- A change that closes a gap or breaks a met item changes its row in the same PR.
- `uv run python -m tools.asvs_check` fails when an item has no row or names a file that is gone. CI runs it.
- Before each release, read the page against the code, fix the rows and set the line above to `Last review: for release X.Y.Z on YYYY-MM-DD`. The release workflow stops without it.

## Encoding and sanitization (1)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 1.1.1 | L2 | Input is decoded once, before it is checked | met | FastAPI and pydantic decode a request once, then validate. `src/stonks/api/app.py` |
| 1.1.2 | L2 | Escaping happens last, at the interpreter | met | Angular templates, bound SQL values, CSV cells at export. `src/stonks/core/csv_cells.py` |
| 1.2.1 | L1 | Output is escaped for its context | met | Angular escapes templates. `src/stonks/mcp/remote/oauth.py` escapes its own pages, `tests/unit/test_csv_cells.py` |
| 1.2.2 | L1 | URLs are built safely, only safe schemes | met | `web/src/app/shared/markdown/sanitize.spec.ts`, `web/src/app/core/auth/auth.guards.spec.ts` |
| 1.2.3 | L1 | JavaScript and JSON are built safely | met | JSON comes from a serializer, no script is built from data. `tests/unit/test_api_safe_json.py` |
| 1.2.4 | L1 | No SQL injection | met | Values are bound, names come from fixed lists. CodeQL runs on every PR. `src/stonks/store/lake.py`, `.github/workflows/ci.yml` |
| 1.2.5 | L1 | No OS command injection | met | Commands are argument lists, never a shell string. `src/stonks/sandbox/worker.py`, `.github/workflows/ci.yml` |
| 1.2.6 | L2 | No LDAP injection | n/a | No LDAP |
| 1.2.7 | L2 | No XPath injection | n/a | No XPath built from input |
| 1.2.8 | L2 | LaTeX is safe | n/a | No LaTeX processor |
| 1.2.9 | L2 | Input in regular expressions is escaped | met | `src/stonks/assistant/catalog.py` |
| 1.3.1 | L1 | Untrusted HTML is sanitized | met | Markdown is rendered with raw HTML off, then sanitized twice. `web/src/app/shared/markdown/marked-renderer.spec.ts` |
| 1.3.2 | L1 | No eval of input | met | Only a person's own code strategy runs, in the sandbox. `tests/integration/test_sandbox_escapes.py` |
| 1.3.3 | L2 | Data for risky contexts is cleaned | met | Spreadsheet formulas are quoted, file names cleaned. `tests/unit/test_csv_cells.py` |
| 1.3.4 | L2 | User SVG is safe | met | SVG uploads are refused. `tests/unit/assistant/test_chat_security.py` |
| 1.3.5 | L2 | User Markdown and templates are safe | met | `web/src/app/shared/markdown/sanitize.spec.ts` |
| 1.3.6 | L2 | No server-side request forgery | met | Webhook hosts must be public, checked again at send. `tests/unit/test_security_netguard.py` |
| 1.3.7 | L2 | No template injection | met | Templates are constants in the code, input only fills fields. `src/stonks/mcp/prompts.py` |
| 1.3.8 | L2 | JNDI is safe | n/a | No Java |
| 1.3.9 | L2 | No memcache injection | n/a | No memcache |
| 1.3.10 | L2 | Format strings are safe | met | Format strings are constants, never input. `src/stonks/mcp/prompts.py` |
| 1.3.11 | L2 | No mail injection | met | Mail is built with `EmailMessage`, which refuses line breaks in headers. `src/stonks/notify/smtp.py`, `tests/unit/test_notify_smtp.py` |
| 1.4.1 | L2 | Memory-safe strings and copies | n/a | Python and TypeScript manage memory. No own native code |
| 1.4.2 | L2 | No integer overflow | n/a | Python and TypeScript manage memory. No own native code |
| 1.4.3 | L2 | Memory is freed safely | n/a | Python and TypeScript manage memory. No own native code |
| 1.5.1 | L1 | XML parsers are locked down | gap | `src/stonks/execution/brokers/ibkr/flex.py` and `src/stonks/ingest/sources/edgar.py` use the standard library parser. It does not load external entities, but we set no limit on entity expansion and no test covers either |
| 1.5.2 | L2 | Untrusted data is deserialized safely | met | The server reads JSON only from the sandbox, model files need a matching digest. `src/stonks/features/ml.py`, `tests/integration/test_sandbox_escapes.py` |

## Validation and business logic (2)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 2.1.1 | L1 | Input rules are documented | met | Every field with its type and limits. `docs/api/rest.md` |
| 2.1.2 | L2 | Rules for combined fields are documented | gap | They live in the code and in single feature pages. No page lists them |
| 2.1.3 | L2 | Business limits are documented | met | `docs/security.md`, `docs/principles.md` |
| 2.2.1 | L1 | Input is checked against expected values | met | Pydantic models on every route. `tests/integration/app/test_api_hardening.py`, `web/openapi.json` |
| 2.2.2 | L1 | Checks run on the server | met | `src/stonks/app/services.py`, `tests/integration/app/multiuser/test_manual_orders_api.py` |
| 2.2.3 | L2 | Combined fields make sense together | met | `tests/integration/app/multiuser/test_manual_orders_api.py`, `tests/unit/test_statement_csv.py` |
| 2.3.1 | L1 | Steps run in order | met | A pending sign-in can only do the second factor. `tests/integration/auth/test_auth_service.py` |
| 2.3.2 | L2 | Business limits are enforced | met | Risk rules on every order. `tests/unit/test_rules_fail_closed.py` |
| 2.3.3 | L2 | An operation succeeds whole or not at all | met | `tests/integration/app/multiuser/test_books_writes_atomic.py` |
| 2.3.4 | L2 | Nothing is booked twice | met | Idempotency keys and locked writes. `tests/integration/app/test_api_hardening.py` |
| 2.4.1 | L2 | Automated abuse is limited | met | 600 requests a minute per credential, sign-in and sign-up limits. `tests/integration/app/test_api_hardening.py` |

## Web frontend (3)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 3.2.1 | L1 | A response is never shown in the wrong context | met | `tests/integration/app/test_api_csp.py`, `tests/integration/app/multiuser/test_assistant_chat_security.py` |
| 3.2.2 | L1 | Text is shown as text | met | Angular binds text. The HTML bindings all pass the sanitizer. `web/src/app/shared/markdown/sanitize.ts` |
| 3.3.1 | L1 | Cookies are Secure and prefixed | met | `__Host-stonks_session` and `__Host-stonks_csrf`. `src/stonks/api/cookies.py`, `tests/integration/app/test_api_auth_hardening.py` |
| 3.3.2 | L2 | SameSite fits the cookie | met | Lax on both. `tests/integration/app/test_api_auth.py` |
| 3.3.3 | L2 | Cookies use the `__Host-` prefix | met | As 3.3.1. `src/stonks/api/cookies.py` |
| 3.3.4 | L2 | The session cookie is HttpOnly | met | `tests/integration/app/test_api_auth.py` |
| 3.4.1 | L1 | HSTS on every response | gap | Caddy sends it for one year with subdomains (`deploy/Caddyfile`). An install served without Caddy sends none |
| 3.4.2 | L1 | CORS allows only known origins | met | Off on servers, one fixed origin in the dev profile. `src/stonks/api/app.py` |
| 3.4.3 | L2 | A strict Content-Security-Policy | gap | The policy has `base-uri 'self'`, the item asks for `'none'`. `src/stonks/api/csp.py` |
| 3.4.4 | L2 | nosniff on every response | met | `src/stonks/api/csp.py`, `tests/integration/app/test_api_csp.py` |
| 3.4.5 | L2 | A referrer policy is set | met | `src/stonks/api/csp.py`, `tests/integration/app/test_api_csp.py` |
| 3.4.6 | L2 | The app cannot be framed | met | `src/stonks/api/csp.py`, `tests/integration/app/test_api_csp.py` |
| 3.5.1 | L1 | Cross-origin requests are refused | met | `X-CSRF-Token` on every write with the cookie. `tests/integration/app/test_api_auth.py` |
| 3.5.2 | L1 | No way around the CORS preflight | n/a | Protection rests on the CSRF token, not on the preflight |
| 3.5.3 | L1 | Writes use POST, PUT, PATCH or DELETE | met | Each of those declares a permission. `tests/integration/app/test_api_permissions.py` |
| 3.5.4 | L2 | Separate apps have separate hostnames | gap | On the home install the monitor and the remote MCP share the hostname on other ports, and cookies ignore the port |
| 3.5.5 | L2 | postMessage checks its sender | n/a | No window messages. Tabs talk over `BroadcastChannel`, which is same origin only |
| 3.7.1 | L2 | Only supported browser technology | met | `web/package.json` |
| 3.7.2 | L2 | Redirects to other hosts are allowlisted | gap | The console follows only its own paths after sign-in. The remote MCP sign-in redirects to any callback a client registered |

## API and web service (4)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 4.1.1 | L1 | Content-Type matches the body | met | `src/stonks/api/static.py`, `tests/unit/test_api_safe_json.py` |
| 4.1.2 | L2 | Only pages redirect from HTTP to HTTPS | gap | Caddy redirects API paths too. `deploy/Caddyfile` |
| 4.1.3 | L2 | Clients cannot set proxy headers | met | `tests/unit/test_deploy_proxy.py` |
| 4.2.1 | L2 | No request smuggling | met | Caddy and uvicorn parse HTTP, no own parser. `deploy/Caddyfile`, `pyproject.toml` |
| 4.3.1 | L2 | GraphQL queries are limited | n/a | No GraphQL |
| 4.3.2 | L2 | GraphQL introspection is off | n/a | No GraphQL |
| 4.4.1 | L1 | WebSockets use TLS | met | The only one is outbound to the price feed, over wss. `src/stonks/streaming/settings.py` |
| 4.4.2 | L2 | WebSocket origin is checked | n/a | No WebSocket server |
| 4.4.3 | L2 | WebSocket tokens follow the session rules | n/a | No WebSocket server |
| 4.4.4 | L2 | WebSocket tokens come from the session | n/a | No WebSocket server |

## Files (5)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 5.1.1 | L2 | Allowed files and sizes are documented | gap | Types and sizes are in `docs/journal.md`, `docs/assistant.md` and `docs/security.md`. What happens to a harmful file is not |
| 5.2.1 | L1 | Uploads have a size limit | met | `tests/integration/app/test_api_hardening.py` |
| 5.2.2 | L1 | Extension and content match | met | The bytes decide the type. `tests/unit/assistant/test_chat_security.py`, `tests/integration/app/test_journal_service.py` |
| 5.2.3 | L2 | Archives are limited before unpacking | n/a | People cannot upload archives. A lab worker's archive needs its own admin token |
| 5.3.1 | L1 | Uploads never run as code | met | Files live outside the web root and are sent by a route. `src/stonks/assistant/attachments.py` |
| 5.3.2 | L1 | Paths never come from user file names | met | `src/stonks/assistant/attachments.py`, `tests/unit/assistant/test_chat_security.py` |
| 5.4.1 | L2 | Downloads set the file name | met | `tests/integration/app/multiuser/test_assistant_chat_security.py` |
| 5.4.2 | L2 | Served file names are encoded | met | `tests/integration/app/multiuser/test_assistant_chat_security.py` |
| 5.4.3 | L2 | Untrusted files are scanned for viruses | gap | No virus scanner |

## Authentication (6)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 6.1.1 | L1 | Sign-in limits are documented | met | `docs/security.md` |
| 6.1.2 | L2 | Words banned in passwords are documented | met | The name, the email and "stonks". `docs/signup.md` |
| 6.1.3 | L2 | All ways to sign in are documented | met | `docs/security.md`, `docs/mcp.md` |
| 6.2.1 | L1 | Passwords have at least 8 characters | met | At least 12. `tests/unit/test_auth_primitives.py` |
| 6.2.2 | L1 | People can change their password | met | `tests/integration/app/test_api_auth.py` |
| 6.2.3 | L1 | A change needs the current password | met | `src/stonks/auth/service.py`, `tests/integration/auth/test_auth_service.py` |
| 6.2.4 | L1 | Common passwords are refused | met | A list of 100,000. `src/stonks/signup/password_screen.py` |
| 6.2.5 | L1 | No rules on character types | met | `src/stonks/auth/passwords.py` |
| 6.2.6 | L1 | Password fields are masked | met | `web/src/app/pages/profile/profile.page.html` |
| 6.2.7 | L1 | Paste and password managers work | met | `web/src/app/pages/signup/signup.page.html` |
| 6.2.8 | L1 | The password is checked exactly as typed | gap | It is NFKC normalized first, as NIST advises, so one password typed on two keyboards matches. A deliberate difference. `src/stonks/auth/passwords.py` |
| 6.2.9 | L2 | 64 characters are allowed | met | Up to 256. `tests/unit/test_auth_primitives.py` |
| 6.2.10 | L2 | No forced password rotation | met | `src/stonks/auth/passwords.py` |
| 6.2.11 | L2 | The banned words are checked | met | `src/stonks/auth/passwords.py` |
| 6.2.12 | L2 | Breached passwords are refused | met | The bundled leaked list, and an online check when switched on. `src/stonks/signup/password_screen.py` |
| 6.3.1 | L1 | Password guessing is limited | met | `tests/integration/auth/test_auth_races.py` |
| 6.3.2 | L1 | No default accounts | met | The first admin has no password until the operator sets one. `tests/integration/auth/test_auth_cli.py` |
| 6.3.3 | L2 | A second factor is required | met | `tests/integration/auth/test_auth_service.py` |
| 6.3.4 | L2 | All ways to sign in are equally strong | gap | The deprecated shared `STONKS_API_TOKEN` still acts as the first admin with no second factor and no expiry |
| 6.4.1 | L1 | First passwords are random and short-lived | met | The person replaces it at the first sign-in before anything else opens. Invite links are random, work once and end after 72 hours. `tests/integration/app/test_api_first_sign_in.py`, `tests/integration/signup/test_invites.py` |
| 6.4.2 | L1 | No secret questions | met | `src/stonks/auth/service.py` |
| 6.4.3 | L2 | A reset does not skip the second factor | met | A reset only sets the password, sign-in still asks for the second factor. `src/stonks/signup/service.py`, `tests/integration/signup/test_signup_service.py` |
| 6.4.4 | L2 | A lost factor needs proof of identity | gap | An admin resets it. No written rule says how the admin checks who asks |
| 6.5.1 | L2 | Codes work once | met | `tests/integration/auth/test_auth_races.py` |
| 6.5.2 | L2 | Short recovery codes are hashed like passwords | gap | They have 80 bits and are stored as plain SHA-256, without a salt. `src/stonks/auth/service.py` |
| 6.5.3 | L2 | Codes come from a secure random source | met | `src/stonks/auth/totp.py` |
| 6.5.4 | L2 | Codes have at least 20 bits | met | 80 bits. `tests/unit/test_auth_primitives.py` |
| 6.5.5 | L2 | Codes expire in 30 seconds | gap | One step of clock drift is accepted each way, so a code can live 90 seconds. `src/stonks/auth/totp.py` |
| 6.6.1 | L2 | SMS codes have safer alternatives | n/a | No codes by phone or SMS |
| 6.6.2 | L2 | Out-of-band codes belong to one request | n/a | No out-of-band sign-in |
| 6.6.3 | L2 | Out-of-band codes are rate limited | n/a | No out-of-band sign-in |
| 6.8.1 | L2 | Two identity providers cannot be mixed up | n/a | No identity provider |
| 6.8.2 | L2 | Assertions are signed | n/a | No identity provider |
| 6.8.3 | L2 | SAML assertions work once | n/a | No SAML |
| 6.8.4 | L2 | The provider's strength is checked | n/a | No identity provider |

## Sessions (7)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 7.1.1 | L2 | Timeouts are documented and justified | gap | 12 hours idle and 7 days are in `docs/security.md`. The reason for being longer than NIST SP 800-63B is not |
| 7.1.2 | L2 | The number of sessions is documented | gap | No cap exists and `docs/security.md` does not say so |
| 7.1.3 | L2 | Federated sessions are documented | n/a | No single sign-on |
| 7.2.1 | L1 | Sessions are checked on the server | met | `src/stonks/auth/service.py` |
| 7.2.2 | L1 | Session tokens are made per session | met | `tests/integration/auth/test_auth_service.py` |
| 7.2.3 | L1 | Session tokens are random, 128 bits or more | met | 32 random bytes. `src/stonks/auth/service.py` |
| 7.2.4 | L1 | A sign-in makes a new token | gap | The second factor at sign-in does. A later step-up check keeps the same token. `src/stonks/auth/service.py` |
| 7.3.1 | L2 | Idle sessions end | met | `tests/integration/auth/test_auth_service.py` |
| 7.3.2 | L2 | Sessions have a hard limit | met | `tests/integration/auth/test_auth_service.py` |
| 7.4.1 | L1 | A signed-out session is dead | met | `tests/integration/auth/test_auth_service.py` |
| 7.4.2 | L1 | Disabling a person ends their sessions | met | `tests/integration/auth/test_auth_edges.py` |
| 7.4.3 | L2 | A factor change can end other sessions | met | A password change ends the other sessions and offers to end API tokens and Telegram. `tests/integration/app/test_api_account_security.py`, `tests/integration/auth/test_first_password_and_access.py` |
| 7.4.4 | L2 | Sign out is easy to find | met | `web/src/app/shell/shell.ts` |
| 7.4.5 | L2 | Admins can end a person's sessions | met | One person from People, one or everyone from the shell. `tests/integration/app/test_api_people.py`, `tests/integration/auth/test_users_cli.py` |
| 7.5.1 | L2 | Sensitive changes need a fresh sign-in | met | A password change needs the current password and a fresh second factor, factor changes a fresh second factor. `tests/integration/auth/test_auth_service.py`, `tests/integration/auth/test_passkeys.py` |
| 7.5.2 | L2 | People see and end their sessions | met | Ending one needs a fresh second factor. `tests/integration/app/test_api_account_security.py`, `tests/integration/auth/test_first_password_and_access.py` |
| 7.6.1 | L2 | Provider and app sessions end together | n/a | No single sign-on |
| 7.6.2 | L2 | A session needs a person's action | n/a | No single sign-on |

## Authorization (8)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 8.1.1 | L1 | Rules per action and per record are documented | met | `docs/security.md` |
| 8.1.2 | L2 | Rules per field are documented | gap | `docs/security.md` covers actions and records, not single fields |
| 8.2.1 | L1 | Every action checks a permission | met | `tests/integration/app/test_api_permissions.py` |
| 8.2.2 | L1 | People reach only their own records | met | `tests/integration/app/test_api_portfolio_scope.py` |
| 8.2.3 | L2 | Restricted fields stay hidden | met | Raw error text goes to admins only. `tests/integration/app/multiuser/test_security_fixes.py` |
| 8.3.1 | L1 | Rules are enforced on the server | met | `src/stonks/auth/policy.py`, `tests/integration/app/test_api_permissions.py` |
| 8.4.1 | L2 | One person's work never touches another's | met | `tests/integration/app/multiuser/test_mcp_isolation.py`, `tests/integration/app/test_api_portfolio_scope.py` |

## Self-contained tokens (9)

The only signed token is the one that opens a job's event stream.

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 9.1.1 | L1 | The signature is checked first | met | `src/stonks/app/stream_tokens.py`, `tests/unit/test_stream_tokens.py` |
| 9.1.2 | L1 | Only allowed algorithms | met | HMAC-SHA256, fixed in the code. `src/stonks/app/stream_tokens.py` |
| 9.1.3 | L1 | Keys come from a trusted place | met | A random key in the server's memory. `src/stonks/app/stream_tokens.py` |
| 9.2.1 | L1 | Expiry is checked | met | `tests/unit/test_stream_tokens.py` |
| 9.2.2 | L2 | The token type is checked | met | The signature covers the purpose. `src/stonks/app/stream_tokens.py` |
| 9.2.3 | L2 | The audience is checked | met | A token names one job. `tests/unit/test_stream_tokens.py` |
| 9.2.4 | L2 | Tokens for two audiences differ | met | The purpose and the job are in the token. `src/stonks/app/stream_tokens.py` |

## OAuth (10)

Two parts use OAuth: the remote MCP is a small authorization server, and the Google Calendar push is a client.

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 10.1.1 | L2 | Tokens reach only who needs them | met | Google tokens stay on the server. `src/stonks/app/calendar_push.py` |
| 10.1.2 | L2 | A client accepts only flows it started | met | A one-time state per person. `src/stonks/app/calendar_push.py` |
| 10.2.1 | L2 | The client is safe from request forgery | met | The same state. `src/stonks/app/calendar_push.py` |
| 10.2.2 | L2 | Two servers cannot be mixed up | n/a | The client talks to one server, Google |
| 10.3.1 | L2 | Only tokens for this service are accepted | met | Tokens are looked up in the memory of the process that issued them. `tests/unit/test_mcp_remote.py` |
| 10.3.2 | L2 | Token scopes are enforced | met | `tests/unit/test_mcp_remote.py` |
| 10.3.3 | L2 | The person behind a token is certain | met | Each sign-in is tied to one personal API token. `tests/unit/test_mcp_remote.py` |
| 10.3.4 | L2 | Required sign-in strength is checked | n/a | No MCP action needs more than the token |
| 10.4.1 | L1 | Redirect addresses match exactly | met | Checked by the MCP library against the registered ones. `src/stonks/mcp/remote/oauth.py` |
| 10.4.2 | L1 | A code works once | gap | It does, but using it again does not revoke the tokens it gave. `src/stonks/mcp/remote/oauth.py` |
| 10.4.3 | L1 | Codes are short-lived | met | 5 minutes. `src/stonks/mcp/remote/settings.py` |
| 10.4.4 | L1 | Only needed grants | met | Code and refresh token only. `src/stonks/mcp/remote/oauth.py` |
| 10.4.5 | L1 | Replayed refresh tokens are caught | gap | Refresh tokens rotate, but an old one used again does not end the sign-in. `src/stonks/mcp/remote/oauth.py` |
| 10.4.6 | L2 | PKCE is required | met | `tests/unit/test_mcp_remote.py` |
| 10.4.7 | L2 | Open client registration is safe | gap | The sign-in page does not name the client or its callback. `src/stonks/mcp/remote/oauth.py` |
| 10.4.8 | L2 | Refresh tokens have a final end | met | The sign-in ends with the personal API token behind it, 365 days at most. `src/stonks/mcp/remote/oauth.py` |
| 10.4.9 | L2 | A person can revoke a sign-in | met | By revoking the API token in the console. `tests/unit/test_mcp_remote.py` |
| 10.4.10 | L2 | Confidential clients prove who they are | met | Checked by the MCP library. `src/stonks/mcp/remote/app.py` |
| 10.4.11 | L2 | Clients get only needed scopes | met | A client never gets more than the API token. `tests/unit/test_mcp_remote.py` |
| 10.5.1 | L2 | ID tokens cannot be replayed | n/a | No OpenID Connect |
| 10.5.2 | L2 | The ID token names the person | n/a | No OpenID Connect |
| 10.5.3 | L2 | Server metadata cannot be faked | n/a | No OpenID Connect |
| 10.5.4 | L2 | The ID token is for this client | n/a | No OpenID Connect |
| 10.5.5 | L2 | Back-channel logout is safe | n/a | No OpenID Connect |
| 10.6.1 | L2 | Only safe response modes | n/a | Not an OpenID provider |
| 10.6.2 | L2 | Nobody can force a logout | n/a | Not an OpenID provider |
| 10.7.1 | L2 | The person agrees to each request | met | They paste their token each time. `tests/unit/test_mcp_remote.py` |
| 10.7.2 | L2 | The consent page says what is granted | gap | It says the tools act as you with the token's limits. It names no client and lists no scopes |
| 10.7.3 | L2 | People can review their consents | gap | The console lists API tokens, not the MCP clients signed in with them |

## Cryptography (11)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 11.1.1 | L2 | A key management policy exists | gap | `docs/operations.md` says how to rotate keys. No page covers the whole life of every key |
| 11.1.2 | L2 | A list of keys and algorithms exists | gap | `docs/security.md` lists stored secrets. Backup, push and deploy keys and certificates are missing |
| 11.2.1 | L2 | Well-known crypto libraries | met | `src/stonks/security/crypto.py` |
| 11.2.2 | L2 | Algorithms can be replaced | met | Versioned tokens and a key ring, password hashes are upgraded at sign-in. `tests/unit/test_security_secretbox.py`, `tests/unit/test_auth_primitives.py` |
| 11.2.3 | L2 | At least 128 bits of strength | met | AES-256 and SHA-256. `src/stonks/security/crypto.py` |
| 11.3.1 | L1 | No weak block modes | met | `src/stonks/security/crypto.py` |
| 11.3.2 | L1 | Only approved ciphers | met | AES-GCM. `src/stonks/security/crypto.py`, `src/stonks/security/file_crypto.py` |
| 11.3.3 | L2 | Encrypted data cannot be altered | met | `tests/unit/test_security_secretbox.py`, `tests/unit/test_security_file_crypto.py` |
| 11.4.1 | L1 | Only approved hashes for security | met | MD5 and SHA-1 only fingerprint data and look up leaked passwords. `src/stonks/lab/manifest.py`, `src/stonks/signup/password_screen.py` |
| 11.4.2 | L2 | Passwords use a slow hash | met | argon2id. `tests/unit/test_auth_primitives.py` |
| 11.4.3 | L2 | Signatures use strong hashes | met | SHA-256. `src/stonks/app/stream_tokens.py` |
| 11.4.4 | L2 | Keys from passwords are stretched | n/a | No key is made from a password |
| 11.5.1 | L2 | Secrets have 128 random bits | gap | Sessions and tokens do. Recovery codes have 80. `src/stonks/auth/totp.py` |
| 11.6.1 | L2 | Approved key types and signatures | met | The WebAuthn and web push libraries pick them. `src/stonks/notify/webpush.py`, `tests/integration/auth/test_passkeys.py` |

## Secure communication (12)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 12.1.1 | L1 | Only TLS 1.2 and 1.3 | met | Caddy's default. `deploy/Caddyfile` |
| 12.1.2 | L2 | Only strong ciphers | met | Caddy's default. `deploy/Caddyfile` |
| 12.1.3 | L2 | Client certificates are checked | n/a | No client certificates |
| 12.2.1 | L1 | TLS between people and the app | met | `deploy/Caddyfile`, `docs/deploy.md` |
| 12.2.2 | L1 | Public certificates are trusted | met | Let's Encrypt. `docs/deploy.md` |
| 12.3.1 | L2 | Every connection is encrypted | gap | Plain HTTP or TCP to the API behind Caddy, the IB gateway and the model server, on internal networks only |
| 12.3.2 | L2 | Clients check certificates | met | No code turns the check off. `tests/unit/test_security_netguard.py` |
| 12.3.3 | L2 | Internal HTTP uses TLS | gap | As 12.3.1. `deploy/compose.yaml` |
| 12.3.4 | L2 | Internal certificates are trusted by name | n/a | No internal certificates, see 12.3.3 |

## Configuration (13)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 13.1.1 | L2 | Every outside connection is documented | gap | No single list of vendors, brokers, push services and webhooks |
| 13.2.1 | L2 | Internal calls use their own short-lived login | gap | The scheduler has its own token (`STONKS_SCHEDULER_TOKEN`), but may still fall back to the shared `STONKS_API_TOKEN` |
| 13.2.2 | L2 | Internal accounts have few rights | met | The image runs as a plain user, a lab worker token reaches only its routes. `Dockerfile`, `tests/integration/app/test_lab_worker_api.py` |
| 13.2.3 | L2 | No default passwords inside | met | The deploy refuses the placeholder. `deploy/scripts/deploy.sh`, `tests/unit/test_deploy_lib.py` |
| 13.2.4 | L2 | Outside hosts are allowlisted | gap | Vendor addresses are fixed in the settings. Nothing blocks other outbound traffic |
| 13.2.5 | L2 | The server may reach only listed hosts | gap | As 13.2.4 |
| 13.3.1 | L2 | A secrets vault is used | gap | Secrets come from the environment or secret files, not from a vault |
| 13.3.2 | L2 | Secrets reach only who needs them | gap | Services share one environment file. `deploy/compose.yaml` |
| 13.4.1 | L1 | No git data in production | met | `.dockerignore` |
| 13.4.2 | L2 | Debug is off | met | The dev profile is opt-in and errors never show internals. `src/stonks/api/errors.py` |
| 13.4.3 | L2 | No directory listings | met | `src/stonks/api/static.py` |
| 13.4.4 | L2 | TRACE is off | met | No route accepts it. `src/stonks/api/app.py` |
| 13.4.5 | L2 | API docs and monitoring are not open | gap | Metrics need a token. `/docs`, `/redoc` and `/openapi.json` are open to anyone who reaches the app |

## Data protection (14)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 14.1.1 | L2 | Sensitive data is sorted into levels | gap | `docs/retention.md` marks personal data. There are no levels |
| 14.1.2 | L2 | Each level has its rules | gap | As 14.1.1 |
| 14.2.1 | L1 | No secrets in URLs | gap | A job stream token (minutes) and a calendar feed token (until revoked) are in the URL, because those clients cannot send headers. Caddy hides only the query token in its log |
| 14.2.2 | L2 | Server caches hold no sensitive data for long | met | Kept answers belong to one person and go after 24 hours. `tests/integration/app/test_api_hardening.py` |
| 14.2.3 | L2 | No data to trackers | met | The console loads nothing from other hosts. `tests/unit/test_api_csp.py` |
| 14.2.4 | L2 | Sensitive data is handled as its level says | gap | Needs the levels of 14.1.1 |
| 14.3.1 | L1 | Signing out clears the browser | gap | The page reloads, the token goes and the answer says `Clear-Site-Data: "cache"`, so the reads the browser kept go too. The console also empties the chats kept for reading offline. Chat drafts and the last choices stay in local storage |
| 14.3.2 | L2 | Sensitive answers are not cached | gap | Exports say `no-store`. Normal API answers say `private, no-cache`: only this person's browser keeps them, it asks again each time, and signing out clears them. A session that ends by itself leaves them, but the console empties the chats kept for reading offline then too |
| 14.3.3 | L2 | Browser storage holds nothing sensitive | gap | Chat drafts and prompt history are stored, and may hold portfolio details |

## Secure coding and architecture (15)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 15.1.1 | L1 | Fix times for weak libraries are documented | gap | Dependabot opens weekly PRs and CI fails on known holes. No page says how fast each severity is fixed |
| 15.1.2 | L2 | A list of all components exists | met | `uv.lock`, `web/package-lock.json`, an SBOM per release in `.github/workflows/release.yml` |
| 15.1.3 | L2 | Heavy work is documented | met | `docs/capacity.md`, `docs/security.md` |
| 15.2.1 | L1 | No component is past its fix time | gap | Needs the fix times of 15.1.1. CI fails on high findings unless `.github/audit/allowlist.json` names them with an end date |
| 15.2.2 | L2 | Heavy work cannot stop the app | met | Lab work runs as limited jobs, request calls time out. `tests/integration/app/test_api_hardening.py` |
| 15.2.3 | L2 | No test code in production | met | The image copies the package, the config and the built console only. `Dockerfile` |
| 15.3.1 | L1 | Answers hold only the needed fields | met | Each route has its answer model. `web/openapi.json` |
| 15.3.2 | L2 | Outside calls do not follow redirects | gap | Webhooks never do. Vendor calls follow them by default |
| 15.3.3 | L2 | Extra fields are refused | met | Request models forbid them. `src/stonks/api/routers/auth.py` |
| 15.3.4 | L2 | The real client address is used | met | `tests/unit/test_deploy_proxy.py` |
| 15.3.5 | L2 | Types are checked | met | Pyright, strict TypeScript and pydantic. `tools/pyright_gate.py`, `web/tsconfig.json` |
| 15.3.6 | L2 | No prototype pollution | gap | No lint rule or test looks for it |
| 15.3.7 | L2 | No parameter pollution | met | Each route says where a value comes from. `web/openapi.json` |

## Logging and errors (16)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 16.1.1 | L2 | All logs are listed | gap | `docs/operations.md` and `docs/retention.md` cover parts. There is no full list |
| 16.2.1 | L2 | Log lines say when, where, who and what | gap | A request line has no person in it. `src/stonks/api/app.py` |
| 16.2.2 | L2 | Log times are UTC | met | `tests/unit/test_logging_json.py`, `tests/unit/test_clock.py` |
| 16.2.3 | L2 | Logs go only to listed places | gap | Needs the list of 16.1.1 |
| 16.2.4 | L2 | Logs share one format | met | JSON lines. `tests/unit/test_logging_json.py` |
| 16.2.5 | L2 | Secrets never reach the log | met | `tests/unit/test_config_secrets.py`, `tests/unit/test_logging_http_clients.py` |
| 16.3.1 | L2 | Every sign-in try is logged | gap | Good tries and failed ones on known accounts are. Tries on unknown accounts are not |
| 16.3.2 | L2 | Refused actions are logged | gap | A refused write leaves a `request.refused` row in the audit log with the person, route and code (`src/stonks/api/errors.py`). A refused read shows only as a 403 in the request log, without the person |
| 16.3.3 | L2 | Tries to get around a control are logged | gap | Changes to controls are logged. Refused input and rate limits are not told apart |
| 16.3.4 | L2 | Unexpected errors are logged | met | `src/stonks/api/errors.py` |
| 16.4.1 | L2 | No log injection | met | JSON escapes every value. `tests/unit/test_logging_json.py` |
| 16.4.2 | L2 | Logs cannot be changed | gap | The audit log refuses changes (`src/stonks/store/migrations_sqlite/010_accounts.sql`). Log files are plain files |
| 16.4.3 | L2 | Logs are kept on another system | gap | They stay on the same machine |
| 16.5.1 | L2 | Errors show nothing internal | met | `src/stonks/api/errors.py`, `tests/integration/app/multiuser/test_security_fixes.py` |
| 16.5.2 | L2 | A failing vendor does not break the app | met | `tests/integration/app/test_api_hardening.py` |
| 16.5.3 | L2 | Errors never let an action through | met | `tests/unit/test_rules_fail_closed.py` |

## WebRTC (17)

| Item | Level | What it asks | Status | Evidence or gap |
| --- | --- | --- | --- | --- |
| 17.1.1 | L2 | The TURN server is closed to inside addresses | n/a | No WebRTC |
| 17.2.1 | L2 | Media keys are managed | n/a | No WebRTC |
| 17.2.2 | L2 | Media uses strong ciphers | n/a | No WebRTC |
| 17.2.3 | L2 | Media is authenticated | n/a | No WebRTC |
| 17.2.4 | L2 | Bad media packets are survived | n/a | No WebRTC |
| 17.3.1 | L2 | Signaling survives a flood | n/a | No WebRTC |
| 17.3.2 | L2 | Signaling survives bad messages | n/a | No WebRTC |
