# Sign-up and accounts

Anyone who reaches Stonks can create an account. Admins can still create accounts too. This page covers how sign-up works, how to set it up, and what a person can do with their own account. The design is in [design/open-signup.md](design/open-signup.md).

```mermaid
flowchart LR
  A[Sign-up form] --> B{Email works?}
  B -- yes --> C[Confirm email link]
  B -- no --> D[Waits for an admin]
  C --> E{Mode}
  E -- open --> F[Sign in, set up 2FA]
  E -- approval --> D
  D -- admin approves --> F
  F --> G[Accept terms] --> H[Paper portfolio]
```

## Modes

`[accounts.signup] mode` in `config/default.toml`, or Settings, System, Sign-up in the console:

- `open` (default): anyone signs up and uses the account once the email is confirmed.
- `approval`: an admin approves every new account after the email is confirmed.
- `closed`: only admins create accounts.

A new account gets `default_role` (`viewer`, or `trader`). Sign-up never gives `admin`. A viewer can paper trade: open paper portfolios and follow strategies in `notify` or `paper` mode. Real money still needs the trader role, a broker connection and the live stage gates.

## Email

Confirmation and password reset links go by email. Set:

- `STONKS_SMTP_HOST`, `STONKS_SMTP_FROM` (and user, password, port as for notifications).
- `STONKS_NOTIFY_PUBLIC_BASE_URL`, the console's public address. Links are built from it, never from a request's host.
- `STONKS_SECRET_KEYS`: queued emails are sealed because they hold a link.

Without email, sign-up still works, but every new account waits for an admin, whose approval stands in for the confirmed email, and "Forgot password" says to ask an admin. The health report warns about this (`signup_email`), and also when sign-up is open with no captcha.

A reset link also confirms the email, but never skips approval mode. Changing a password or disabling an account revokes its open links.

Links work once. A confirm link lasts `verify_link_hours` (48), a reset link `reset_link_minutes` (30). A new link replaces the old one.

## Abuse protection

- The sign-up answer is the same whether or not the email has an account. An existing address gets an email that says so instead.
- Limits per IP (`per_ip_per_hour`, `per_ip_per_day`): over the limit, 429 with `Retry-After`. An IPv6 client counts as its whole /64 network. Behind a reverse proxy, list the proxy in `api.trusted_proxies`, or every client shares the proxy's limit; health warns when sign-up traffic seems to come from an untrusted private address.
- Limits per address (`emails_per_address_per_hour`, `..._per_day`): past them the answer is the same but no email goes out, so nobody can block someone else's reset with a 429.
- Past `max_new_accounts_per_day`, new accounts still get a confirmation link and also wait for an admin; admins get one alert that day. The answer is the same as below the cap.
- A second sign-up on an address that was never confirmed takes over that account's name and password and sends a new link (nobody proved the mailbox yet, so the newest sign-up wins).
- Disposable email domains are refused (`disposable_email = "block"`). `blocked_domains` and `allowed_domains` add your own rules.
- Passwords: 12 to 256 characters, any characters, checked against a bundled list of 100,000 leaked passwords, and refused when they are just your name, email or "stonks". `password_screen_online = true` (config file only) also asks Have I Been Pwned (only the first 5 characters of a hash leave the server).
- An optional captcha: `captcha = "turnstile"` or `"hcaptcha"`, `captcha_site_key`, and the secret in `STONKS_CAPTCHA_SECRET`. Without the secret, sign-up is refused rather than unprotected.
- A hidden form field catches simple bots.

## Terms and notices

New accounts accept the Terms, the Privacy notice and the risk notice. The texts are `config/legal/terms.md`, `privacy.md` and `risk.md` (drafts: have them reviewed before opening sign-up). Each has a version (`terms_version`, `privacy_version`, `risk_version`). Raise one after changing the text: everyone accepts again at their next change. Until then, any change answers 403 `consent_required`. Reading, signing out, exporting data and deleting the account always work.

## Quotas

`[accounts.quotas]` limits what one person uses. Admins have no limits. An admin can raise or remove a limit for one person (`PATCH /api/auth/users/{id}/quotas`).

| Quota | Default |
|-------|---------|
| Lab runs a day (backtests, lab runs, sweeps) | 20 |
| Lab runs at once | 2 |
| Data credits a day (EODHD credits of on-demand fetches) | 1000 |
| Price alerts on | 50 |
| Screen alerts on | 10 |
| Assistant messages a day | 100 |
| Data exports a day | 1 |
| Portfolios (not archived; each runs in the daily tick) | 5 |
| Strategy follows on | 20 |

Over a limit: 429 `quota_exceeded` with what was used, the limit and when it resets. People see their use on their profile (`GET /api/account/quotas`).

## Your own account

- **Reset your password** from the sign-in page with an emailed link. It signs you out everywhere and revokes your API tokens. Your second factor stays.
- **Download your data** (`POST /api/account/exports`, fresh second factor): a zip of your rows, without secrets, ready for 7 days.
- **Delete your account** (`DELETE /api/account`, type `DELETE`, fresh second factor). Your personal data is erased. Trades and the audit log stay without your name, because the records must be kept. Refused while you are the only admin, or while a broker portfolio is live or has open orders.

## For admins

- Console: Admin, Users, New sign-ups. Approve or delete waiting accounts.
- Shell: `stonks users signups [--pending]`, `stonks users approve --email E`, `stonks users delete --email E --yes`.
- MCP: `list_signups` and `get_my_quotas` (read only).
- The `account_cleanup` job (daily, 04:30 UTC) deletes accounts whose email was never confirmed after `unverified_days` (7), deletes expired exports, and prunes old rate-limit rows and spent links.

## Error codes

`signup_closed`, `captcha_failed`, `rate_limited`, `email_invalid`, `email_domain_blocked`, `name_invalid`, `password_too_short`, `password_too_long`, `password_common`, `consent_missing`, `link_used`, `link_invalid`, `email_unavailable`, `email_unverified`, `awaiting_approval`, `consent_required`, `quota_exceeded`, `last_admin`, `live_portfolio`. Field errors are 422 with `errors: [{field, code, message}]`.
