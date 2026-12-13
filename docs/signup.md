# Sign-up and accounts

Anyone who reaches Stonks can create an account. Admins can still create accounts too. On the family install (the home PC reached over Tailscale) the defaults follow the owner's decisions S1 to S7 in [requirements/decisions.md](requirements/decisions.md): new accounts are traders at once, real money needs an admin's say-so per person, and there are no per-person quotas or sign-up limits. This page covers how sign-up works, how to set it up, and what a person can do with their own account. The design is in [design/open-signup.md](design/open-signup.md).

```mermaid
flowchart LR
  A[Sign-up form] --> B{Email works?}
  B -- yes --> C[Confirm email link]
  B -- no --> D[Waits for an admin]
  C --> E{Mode}
  E -- open --> F[Sign in, set up 2FA]
  E -- approval --> D
  D -- admin approves --> F
  F --> G[Accept terms] --> H[Paper, lab, screens]
  H --> I{Admin allows real money?}
  I -- yes --> J[Real money stages]
```

## Modes

`[accounts.signup] mode` in `config/default.toml`, or Settings, System, Sign-up in the console:

- `open`: anyone signs up and uses the account once the email is confirmed.
- `approval`: an admin approves every new account after the email is confirmed.
- `closed`: only admins create accounts.
- Unset (the default): `open` when the console is served over HTTPS and email works, `approval` otherwise.

`open` is never in force without HTTPS and working email: it then works as `approval`, and `GET /api/auth/signup` reports the mode in force. Changing the mode in the console needs a fresh second factor and a reason, and is audited.

A new account gets `default_role`: `trader` by default (paper portfolios, the lab and screens at once), or `viewer`. Sign-up never gives `admin`.

## Real money

Real money stays locked for a self-registered account until all of these hold. Each refusal lists every missing item at once (409 `real_money_locked` with `blockers`):

1. The email is confirmed.
2. An authenticator app is set up.
3. The current terms and risk notice are accepted.
4. An admin allowed real money for that person.

Locked actions: connecting a broker, moving a follow to Approve each trade or Automatic, placing or approving an order on a real-money portfolio, and moving a portfolio up to a Real money stage. The broker, the live stage gates and the 20 paper days still apply on top.

An admin allows or takes back real money on the People page (row menu), with `PUT /api/auth/users/{id}/real-money` (`granted`, `reason`, fresh second factor) or `stonks users real-money --email E --grant|--revoke --reason "..."`. Each change is audited with its reason. Taking it back pauses the person's approve and automatic follows; paper goes on. A person sees what they still miss with `GET /api/auth/me/real-money`. Admins hold real money by their role. An account an admin creates gets the grant from that admin, and accounts that existed before the grant keep what they had.

## Email

Confirmation and password reset links go by email. Set:

- `STONKS_SMTP_HOST`, `STONKS_SMTP_FROM` (and user, password, port as for notifications).
- `STONKS_NOTIFY_PUBLIC_BASE_URL`, the console's public address. Links are built from it, never from a request's host.
- `STONKS_SECRET_KEYS`: queued emails are sealed because they hold a link.

Without email, sign-up still works, but every new account waits for an admin, whose approval stands in for the confirmed email, and "Forgot password" says to ask an admin. The health report warns about this (`signup_email`). Sign-up with no captcha is the default (owner decision S7) and is not a warning.

A reset link also confirms the email, but never skips approval mode. Changing a password or disabling an account revokes its open links.

Links work once. A confirm link lasts `verify_link_hours` (24), a reset link `reset_link_minutes` (30). A new link replaces the old one. Resend sends at most `resend_per_hour` (5) confirm links an hour. Past that the answer is the same and no link goes out.

A reset never skips the second factor. When the account has an authenticator, the reset page also asks for a code or a recovery code, and the link stays usable until both pass. Sign-in after a reset still asks for the code.

### Lost the authenticator and the recovery codes

A person who signed up themselves and lost both can start a reset from the code screen of sign-in ("Lost the recovery codes too?"). It works like this:

1. Stonks mails a link to the account address. It works for `recovery_link_hours` (24).
2. Opening the link starts a wait of `recovery_wait_hours` (72). The account is told at once on every channel: a security email, the feed, push and Telegram.
3. During the wait, anyone signed in to the account can cancel the reset from Profile, Security.
4. After the wait, the next sign-in with the password clears the second factor, and the person sets up a new authenticator.

A person who lost the password too opens a reset link first, asks from the reset page, and after the wait uses a new reset link, which then needs no code.

An account an admin made asks the admin instead (`stonks users reset-2fa`).

### Security emails

Security emails go out even when email alerts are off: a sign-in from a new device, a password change or reset, a second factor reset, a lost second factor request and an account deletion. The event still reaches the feed, push and Telegram as usual, without a second email. No marketing email is ever sent.

### Another address for alerts

In Notifications, More channels, a person can send alert emails to another address. That address first gets a confirmation link, and no alert goes there until someone opens it. Until then alerts keep going to the address in use. Choosing the account address again needs no link.

## Abuse protection

The family install is reachable only over Tailscale, so the sign-up limits, the bot challenge and the disposable-email block are off by default (decision S7). Each stays a setting an admin can turn on.

- The sign-up answer is the same whether or not the email has an account. An existing address gets an email that says so instead.
- Limits per IP (`per_ip_per_hour`, `per_ip_per_day`): off (empty) by default. When set, over the limit is 429 with `Retry-After`. An IPv6 client counts as its whole /64 network. Behind a reverse proxy, list the proxy in `api.trusted_proxies`, or every client shares the proxy's limit; health warns when sign-up traffic seems to come from an untrusted private address.
- Limits per address (`emails_per_address_per_hour`, `..._per_day`): off by default. When set, past them the answer is the same but no email goes out, so nobody can block someone else's reset with a 429.
- `max_new_accounts_per_day`: off by default. When set, past it new accounts still get a confirmation link and also wait for an admin; admins get one alert that day. The answer is the same as below the cap.
- A second sign-up on an address that was never confirmed takes over that account's name and password and sends a new link (nobody proved the mailbox yet, so the newest sign-up wins).
- Disposable email domains: allowed by default (`disposable_email = "allow"`); `"block"` refuses them. `blocked_domains` and `allowed_domains` add your own rules.
- Passwords: 12 to 256 characters, any characters, checked against a bundled list of 100,000 leaked passwords, and refused when they are just your name, email or "stonks". `password_screen_online = true` (config file only) also asks Have I Been Pwned (only the first 5 characters of a hash leave the server).
- An optional captcha (off by default): `captcha = "turnstile"` or `"hcaptcha"`, `captcha_site_key`, and the secret in `STONKS_CAPTCHA_SECRET`. Without the secret, sign-up is refused rather than unprotected.
- A hidden form field catches simple bots.

## Terms and notices

New accounts accept the Terms, the Privacy notice and the risk notice. The texts are `config/legal/terms.md`, `privacy.md` and `risk.md` (drafts: have them reviewed before opening sign-up). Each has a version (`terms_version`, `privacy_version`, `risk_version`). Raise one after changing the text: everyone accepts again at their next change. Until then, any change answers 403 `consent_required`. Reading, signing out, exporting data and deleting the account always work.

## Quotas and the vendor budget

There are no per-person quotas by default (decision S6). `[accounts.quotas]` keeps each limit as a setting, empty (no limit) unless an admin sets one: lab runs a day, lab runs at once, data credits a day, price alerts on, screen alerts on, assistant messages a day and data exports a day. Admins are exempt from any limit set. An admin can set a limit for one person (`PATCH /api/auth/users/{id}/quotas`). Over a set limit: 429 `quota_exceeded` with what was used, the limit and when it resets. People see their use on their profile (`GET /api/account/quotas`).

The one shared limit is the vendor's daily allowance. Fetches a person starts (a universe ensure, a lab run with Fetch missing data) draw from it and stop short of a reserve the daily trading run and the backfill keep, `[ensure.vendor_budget]`:

| Key | Default | Meaning |
|-----|---------|---------|
| `enabled` | `true` | Check the budget before an on-demand fetch. |
| `reserve_fraction` | `0.1` | Part of the daily limit kept for the tick and the backfill. |
| `reserve_calls` | unset | A fixed reserve in vendor units; wins over the fraction. |
| `daily_limit` | unset | The limit when the vendor does not name one. |

The vendor's own count of today's calls is read first (free on EODHD), so the backfill's and the tick's calls count. An ensure names its cost (`estimated_calls` in its report) and is refused with a plain sentence (409) only when it does not fit. When the count cannot be read, nothing is refused.

## Your own account

- **Reset your password** from the sign-in page with an emailed link. It signs you out everywhere and revokes your API tokens. Your second factor stays.
- **Download your data** (`POST /api/account/exports`, fresh second factor): a zip of your rows, without secrets, ready for 7 days.
- **Delete your account** (`DELETE /api/account`, type `DELETE`, fresh second factor). Your personal data is erased: email, name, password, second factor, sessions, tokens, broker connections, push devices, Telegram link, alerts, screens, watchlists, assistant history and the notes you wrote on your portfolios. Orders, fills, your alert feed and the audit log stay without your name, under a pseudonymous id, for the tax and journal history (decision ACCT5). Paper portfolios are archived as "Deleted portfolio". Refused while you are the only admin, or while a broker portfolio is live or has open orders.

## For admins

- Console: Admin, Users, New sign-ups. Approve or delete waiting accounts. An account someone used is disabled first, then deleted with the typed word DELETE.
- Console: People, row menu, Allow real money or Take back real money.
- Shell: `stonks users signups [--pending]`, `stonks users approve --email E`, `stonks users delete --email E --yes`, `stonks users real-money --email E --grant|--revoke --reason "..."`.
- MCP: `list_signups` and `get_my_quotas` (read only).
- The `account_cleanup` job (daily, 04:30 UTC) deletes accounts whose email was never confirmed after `unverified_days` (7), deletes expired exports, and prunes old rate-limit rows and spent links.

## Error codes

`signup_closed`, `captcha_failed`, `rate_limited`, `email_invalid`, `email_domain_blocked`, `name_invalid`, `password_too_short`, `password_too_long`, `password_common`, `consent_missing`, `link_used`, `link_invalid`, `second_factor_required`, `email_unavailable`, `email_unverified`, `awaiting_approval`, `consent_required`, `quota_exceeded`, `real_money_locked`, `last_admin`, `live_portfolio`. Field errors are 422 with `errors: [{field, code, message}]`.
