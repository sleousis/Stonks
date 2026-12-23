# Runbook: lost device, leaked token or break-in

Use this when a phone or the PC is lost or stolen, when an API token, password or key leaked, or when something looks wrong: an order nobody placed, a sign-in alert you do not know, a change you did not make.

Do the first three steps at once and look for the cause later. They are safe to do for nothing: trading resumes when you say so, and everyone signs in again.

```mermaid
flowchart LR
  A[something is wrong] --> B[1 stop trading]
  B --> C[2 sign out every session]
  C --> D[3 revoke tokens]
  D --> E[4 change keys]
  E --> F[5 check orders and the audit log]
  F --> G[6 resume]
```

Target: steps 1 to 3 in under 15 minutes.

What each threat could reach, and what stops it, is in the [threat model](../threat-model.md).

## Pick your case

| What happened | Do |
|---|---|
| Your phone is gone | [From another device](#your-phone-is-gone), no shell needed |
| A token leaked | Profile, API tokens, Revoke. Then steps 4 and 5. If it had `trade` or `admin`, do step 1 first |
| Someone knows a password or is in an account | Steps 1 to 5 |
| The PC is gone, or a program on it is hostile | Step 1, then [the PC itself](#the-pc-is-gone-or-hostile). New keys are useless on a machine that still leaks them |
| The GitHub account is taken over | Pause updates first: `stonks-deploy pause --reason "GitHub account"`, or Pause on the Deploys page. Then all steps |

## Your phone is gone

On any other device, signed in as yourself:

1. Use **Stop trading** if you trade real money.
2. Profile, Signed-in devices: **Sign out everywhere else**.
3. Remove the phone from the tailnet in the Tailscale admin console, Machines. It then cannot reach Stonks at all.
4. Profile: revoke every API token you made on the phone and remove its passkey.
5. Unlink Telegram and remove the phone's push device in Notifications. Your chat can stop trading, and alerts show on a lock screen.
6. Change your password. If the code app was on that phone, ask an admin to reset your second factor. Do it in that order, because after the reset the password alone is enough to set up a new code app.
7. Erase the phone from afar (Apple Find My or Google Find Hub), and change the password of your mailbox.
8. If the broker's app was on it, tell the broker. At Interactive Brokers the phone also approves the gateway's weekly login.
9. Look through [step 5](#5-check-orders-and-the-audit-log).

No other signed-in device? Ask an admin, or do steps 1 to 3 below on the PC.

## Before the commands

Run them on the PC, in the Stonks folder, with `STONKS_DATA_DIR` set to the app's data folder. The app may keep running. On Docker, write `docker compose run --rm --no-deps api stonks` in place of `uv run stonks`.

## 1. Stop trading

In the console use **Stop trading** on any page, or send `/kill` to the Telegram bot for your own portfolios. For everyone at once:

```bash
uv run stonks halts kill --scope global --reason "security incident"
```

It stops every new order and cancels the working ones at the broker. Open the broker's own app as well and check that nothing is working there. If Stonks does not answer, cancel there and stop the app.

## 2. Sign out every session

A new password for each person, then a new code app for everyone. Keep this order. After the second command the password alone is enough to set up a new code app, so it must be one the attacker does not know.

```bash
uv run stonks users list
uv run stonks users reset-password --email you@example.com
uv run stonks users reset-2fa --all
```

- The first command lists the people. Run the second once per person. It asks for the new password without showing it.
- The third asks you to type `RESET EVERY SECOND FACTOR`.
- For one person only, use `--email` in place of `--all`.
- If a person's mailbox may be taken over too, disable the account until the mailbox is safe: `uv run stonks users disable --email you@example.com`. The last admin cannot be disabled.

Tell everyone their new password in person or by phone, never by the mailbox or chat that may be read.

## 3. Revoke tokens

Step 2 already did it: both resets revoke each person's API tokens and unlink their Telegram chat. Two things are left:

- `STONKS_API_TOKEN` in `.env`, the old shared token: delete the line and restart the app.
- The clients that used a token stop now: the MCP server, the backup script, and the deployer on the PC. Give them new tokens only after step 5. While the deployer has none, it installs nothing.

## 4. Change keys

Change only what may have leaked. If the PC or `.env` was read, that is everything here. Change each key where it was issued first, then in `.env`, then restart the app.

| Key | How |
|---|---|
| Broker keys and logins | Delete the key or change the password at the broker, then connect again in Stonks. For the IBKR gateway see [gateway-reauth.md](gateway-reauth.md#change-the-gateway-users-password) |
| `STONKS_SECRET_KEYS` (master key) | [Rotating the master key](../security.md#rotating-the-master-key), then change every broker key too. Whoever has the old key and a copy of the database can open what it sealed |
| `EODHD_API_KEY` | New key in the EODHD account |
| `STONKS_TELEGRAM_BOT_TOKEN` | `/revoke` at BotFather |
| `STONKS_BACKUP_KEYS` and the bucket keys | New bucket key at the provider, new backup key in front of the old one. Old copies still open with the old key, so delete them once new ones exist |
| Mail password, `STONKS_ASSISTANT_API_KEY`, monitor and metrics tokens | New value where it was issued |
| GitHub | New password, sign out all sessions, remove unknown keys and apps, and read the latest commits on `main` before updates resume |
| Tailscale | Remove machines you do not know |

## 5. Check orders and the audit log

1. Compare the broker's own order list with Stonks, for each portfolio that trades real money:

   ```bash
   uv run stonks orders list --portfolio <id>
   uv run stonks reconcile run --portfolio <id>
   ```

   An order the broker has and Stonks does not was placed outside Stonks. Call the broker. See [reconcile-drift.md](reconcile-drift.md).
2. Open System, Audit log, from the day before it started. Look at `auth.` (sign-ins, new tokens, resets), `user.` (new admins, changed emails) and `connection.` rows, at changed settings, and at addresses you do not know. Export it as CSV and keep the file.
3. Check People for accounts and admins you did not make, and the Deploys page for an update you did not expect.
4. If someone could write on the PC, the audit log there may be changed too. Trust the broker's records and an older backup more.

## 6. Resume

When you know what happened, or have changed everything that could have leaked:

```bash
uv run stonks halts list
uv run stonks halts resume <halt-id> --reason "incident closed"
```

It asks for `RESUME TRADING` when real money is covered. Make new tokens for the clients of step 3, and resume updates if you paused them. Write down what happened and when, and if a control was missing, add it to the gaps in the [threat model](../threat-model.md#open-gaps).

If another person's data may have been read, changed or lost, follow [the personal data breach runbook](personal-data-breach.md) as well. It has the 72 hours to tell the data protection authority and how to tell the people affected.

## The PC is gone or hostile

1. Stop trading at the broker, in its own app or by phone. Stonks on that machine is not yours any more.
2. Remove the PC from the tailnet in the Tailscale admin console.
3. Do all of step 4 from a clean device.
4. Set up Stonks on a clean machine from the encrypted copy in the bucket: [restore.md](restore.md#from-the-bucket-after-a-lost-machine). Use a copy from before the break-in, and do steps 1 to 3 there before anyone signs in.

## Drill

Do it twice a year, and after a change to this page.

**The commands.** `tests/integration/test_security_incident_drill.py` runs the commands of steps 1 to 3 as they stand on this page, on a scratch install with three people. It checks that trading is stopped, every session and token is dead, and the time is under 15 minutes. CI runs it, so a renamed command fails the build.

**The person.** Nobody's hands are in that test. Time yourself from "something is wrong" to the end of step 3, on a scratch data folder and never the live one, finding this page and the PC included. Write the result here.

| Date | What | Steps 1 to 3 |
|---|---|---|
| 2026-12-14 | Commands only, run by a script on the home PC: scratch data, three people, the second factor reset one person at a time | 27 seconds |
| not done yet | A person, from the alarm to the end of step 3 | |
