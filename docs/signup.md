# Sign-up and accounts

Anyone who reaches Stonks can create an account. Admins can still create accounts too. On the family install (the home PC reached over Tailscale) the defaults follow the owner's decisions S1 to S10 in [requirements/decisions.md](requirements/decisions.md): new accounts are traders at once, real money is each trader's own responsibility with no admin step, and there are no per-person quotas or sign-up limits. This page covers how sign-up works, how to set it up, and what a person can do with their own account. The design is in [design/open-signup.md](design/open-signup.md).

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
  H --> I[Connect a broker, approve a strategy] --> J[Real money stages]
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

Real money is the full responsibility of each trader, who has been warned and accepted the risk notice. No admin allows it or takes it away. Each person clears these checks alone, and a refusal lists every missing item at once (409 `real_money_locked` with `blockers`):

1. The email is confirmed (self-registered accounts).
2. An authenticator app is set up.
3. The current terms and risk notice are accepted.

They come before a new real-money step: connecting a broker, moving a follow to Approve each trade or Automatic, a first order on a real-money portfolio, and moving a portfolio up to a Real money stage. An account an admin created accepts the terms and the risk notice too. Follows that run already keep trading, and the next thing that opens a position asks.

Closing a position, cancelling an order, rejecting a ticket, moving a stage down and Stop trading never wait, not even when a new version of the terms is out.

The broker, the approval check, the live stage gates and the 20 paper days still apply, and so do the risk limits, halts and broker checks. Approving a strategy and letting one blocked order of your own through are the trader's own too, see [operations.md](operations.md).

A person sees what they still miss with `GET /api/auth/me/real-money`. An admin who helps somebody reads the same list with `GET /api/auth/users/{id}/real-money`, and can change nothing there. A follow that an earlier version paused when an admin took real money back stays paused until its owner turns it on.

## Email

Confirmation and password reset links go by email. Set:

- `STONKS_SMTP_HOST`, `STONKS_SMTP_FROM` (and user, password, port as for notifications).
- SPF, DKIM and DMARC records on the sender's domain, as your mail provider describes. Check them with `uv run python -m stonks.notify mail-check`. The Health page warns while one is missing. Put your provider's DKIM selector in `STONKS_SMTP_DKIM_SELECTOR`, else the common ones are tried.
- `STONKS_NOTIFY_PUBLIC_BASE_URL`, the console's public address. Links are built from it, never from a request's host.
- `STONKS_SECRET_KEYS`: queued emails are sealed because they hold a link.

Without email, sign-up still works, but every new account waits for an admin, whose approval stands in for the confirmed email, and "Forgot password" says to ask an admin. The health report warns about this (`signup_email`). When an admin set sign-up to Open on purpose, the same problem fails `stonks health` instead, since people expect the confirmation email (REQ-OPS-DEP-24). Sign-up with no captcha is the default (owner decision S7) and is not a warning.

A reset link also confirms the email, but never skips approval mode. Changing a password or disabling an account revokes its open links.

Links work once. A confirm link lasts `verify_link_hours` (24), a reset link `reset_link_minutes` (30). A new link replaces the old one. Resend sends at most `resend_per_hour` (5) confirm links an hour. Past that the answer is the same and no link goes out.

A reset never skips the second factor. When the account has an authenticator, the reset page also asks for a code or a recovery code, and the link stays usable until both pass. Sign-in after a reset still asks for the code.

### Invite a person

An admin adds a person in People with a name, an email and a role. Stonks mails them a link that works once, for `invite_link_hours` (72). They choose their own password with it, then sign in and set up their authenticator app.

Without email, the link shows once to the admin, who shares it privately. A person who lost it gets a new one from People, and the old one stops working. The invite ends when a password is set another way or the account is disabled.

An admin can still set a first password instead. The person replaces it at their first sign-in, before anything else opens.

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
- `alert_per_day` (default 50): past this many new self-service accounts in any 24 hours, admins get one high alert that day. It only warns: nobody waits. Empty turns it off. New sign-ups also shows where each account signed up from (Tailscale, Home network, Internet), and the country of the sign-up address when the server has a country list (below).

### The country of a sign-up

Stonks ships no geo-IP data. To see countries, download a free IP to country range file and point `[accounts] geoip_country_file` at it, for example in `config/local.toml`:

```toml
[accounts]
geoip_country_file = "data/geoip/dbip-country-lite.csv.gz"
```

The file is a CSV of ranges, one per line: `first_ip,last_ip,country_code`, plain or gzipped. DB-IP's "IP to Country Lite" (https://db-ip.com/db/download/ip-to-country-lite, CC BY 4.0, no account) has that shape. It is read once, and again when the file changes, into about 12 MB of memory. Private, Tailscale and unknown addresses show no country. Without the file, or when it cannot be read, the list shows the words alone (REQ-ACCT-REG-14).
- `max_new_accounts_per_day`: off by default. When set, past it new accounts still get a confirmation link and also wait for an admin; admins get one alert that day. The answer is the same as below the cap.
- A second sign-up on an address that was never confirmed takes over that account's name and password and sends a new link (nobody proved the mailbox yet, so the newest sign-up wins).
- Disposable email domains: allowed by default (`disposable_email = "allow"`); `"block"` refuses them. `blocked_domains` and `allowed_domains` add your own rules.
- Passwords: 12 to 256 characters, any characters, checked against a bundled list of 100,000 leaked passwords, and refused when they are just your name, email or "stonks". `password_screen_online = true` (config file only) also asks Have I Been Pwned (only the first 5 characters of a hash leave the server).
- An optional captcha (off by default): `captcha = "turnstile"` (Cloudflare, which shows no puzzle), `captcha_site_key`, and the secret in `STONKS_CAPTCHA_SECRET`. Without the secret, sign-up is refused rather than unprotected.
- A hidden form field catches simple bots.

## Terms and notices

New accounts accept the Terms, the Privacy notice and the risk notice. The texts are `config/legal/terms.md`, `privacy.md` and `risk.md` (drafts: have them reviewed before opening sign-up). Each has a version (`terms_version`, `privacy_version`, `risk_version`). `{contact}` in a text becomes the address in `accounts.signup.contact_email`. Raise the version after changing a text: everyone accepts again at their next change. Someone who does not want to accept can look around, sign out or delete the account. Until they accept, any change answers 403 `consent_required`. Reading, signing out, exporting data and deleting the account always work, and so does whatever only closes a position or stops trading: a sale, a cancel, rejecting a ticket, turning a follow off, disconnecting a broker and Stop trading. The Orders and Stop trading pages stay open in the console for that.

The contact page (`/legal/contact`, `GET /api/auth/contact`) is public too. Set its address in System settings, Sign-up and quotas, Contact email (`accounts.signup.contact_email`). Never write it in `config/default.toml`: the repository is public. Until it is set, the page says that no address is set.

## Quotas and the vendor budget

There are no per-person quotas by default (decision S6). `[accounts.quotas]` keeps each limit as a setting, empty (no limit) unless an admin sets one: lab runs a day, lab runs at once, data credits a day, price alerts on, screen alerts on, assistant messages a day and data exports a day. Admins are exempt from any limit set. An admin can set a limit for one person (`PATCH /api/auth/users/{id}/quotas`). Over a set limit: 429 `quota_exceeded` with what was used, the limit and when it resets. People see their use on their profile (`GET /api/account/quotas`).

The one shared limit is the vendor's daily allowance. Fetches a person starts (a universe ensure, a lab run with Fetch missing data) draw from it and stop short of a reserve the daily trading run and the backfill keep, `[ensure.vendor_budget]`:

| Key | Default | Meaning |
|-----|---------|---------|
| `enabled` | `true` | Check the budget before an on-demand fetch. |
| `reserve_fraction` | `0.1` | Part of the daily limit kept for the trading run and the backfill. |
| `reserve_calls` | unset | A fixed reserve in vendor units; wins over the fraction. |
| `daily_limit` | unset | The limit when the vendor does not name one. |

The vendor's own count of today's calls is read first (free on EODHD), so the backfill's and the trading run's calls count. An ensure names its cost (`estimated_calls` in its report) and is refused with a plain sentence (409) only when it does not fit. When the count cannot be read, nothing is refused.

## Your own account

- **Reset your password** from the sign-in page with an emailed link. It signs you out everywhere and revokes your API tokens. Your second factor stays.
- **Download your data** (`POST /api/account/exports`, fresh second factor): a zip of your rows as JSON and CSV, without secrets, with the universes you made. One a day. The link works for 24 hours, and a notice in your feed says when it is ready.
- **Delete your account** (`DELETE /api/account`, type `DELETE` and your password, fresh second factor). At once: your follows go off, the working orders on your paper portfolios and your waiting tickets are cancelled, and every session, API token, open email link, push device, Telegram link and calendar link is revoked. The dialog lists the positions that stay at your broker account. Sign in within 7 days to keep the account: after your password the sign-in page says the day and asks whether to keep it, and only a finished sign-in does. Your follows stay off until you turn them on. After 7 days the `account_cleanup` job erases your personal data: email, name, password, second factor, sessions, broker connections, alerts, screens, watchlists, assistant history and the notes you wrote on your portfolios. Orders, fills, your alert feed and the audit log stay without your name, under a pseudonymous id, for the tax and journal history (decision ACCT5). Paper portfolios are archived as "Deleted portfolio". Refused while you are the only admin, or while a broker portfolio trades real money or has open orders. A restore keeps what you decided after the backup: a deletion asked for later still runs, and one you cancelled stays cancelled.

## For admins

- Console: Admin, Users, New sign-ups. Approve or delete waiting accounts. An account someone used is disabled first, then deleted with the typed word DELETE.
- Shell: `stonks users signups [--pending]`, `stonks users approve --email E`, `stonks users delete --email E --reason "..." --yes` (the reason goes to the audit log, the console asks for it too), `stonks users export --email E --out FILE` (the same zip the person gets).
- MCP: `list_signups` and `get_my_quotas` (read only).
- The `account_cleanup` job (daily, 04:30 UTC) deletes accounts whose email was never confirmed after `unverified_days` (7), erases accounts 7 days after their owner asked, deletes expired exports, and prunes old rate-limit rows and spent links. A step or a record it cannot handle does not stop the rest: the run is marked failed, names the steps under `failed` and alerts the admins, and the next run tries again.

## How deletion and export find the data

Each area that stores a person's rows has one hook module in `src/stonks/accounts/hooks/` (notify, assistant, journal, screener, imports, connections, universes and more). A deletion request calls every hook's stop step at once (follows, working orders, ways in), the erasure calls every hook's erase step and the export calls every hook's export step. A new area adds one module and edits no list. A test fails when a table with a `user_id` or `owner_id` column is named by no hook.

The erasure is all or nothing. When a table refuses a write, nothing is deleted, an `account.deletion_incomplete` row in the audit log names the table, and the daily cleanup tries again until it works.

## Error codes

`signup_closed`, `captcha_failed`, `rate_limited`, `email_invalid`, `email_domain_blocked`, `name_invalid`, `password_too_short`, `password_too_long`, `password_common`, `consent_missing`, `link_used`, `link_invalid`, `second_factor_required`, `email_unavailable`, `email_unverified`, `awaiting_approval`, `consent_required`, `quota_exceeded`, `real_money_locked`, `last_admin`, `live_portfolio`. Field errors are 422 with `errors: [{field, code, message}]`.
