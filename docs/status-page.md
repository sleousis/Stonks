# Status page

Stonks has a public status page. Anyone can open it, from any network, with no login and no Stonks account. It shows whether each part of the platform works, its response time and uptime, and past incidents.

It runs outside the Stonks app. When the app is down or still starting, the page still loads and shows the app as down.

## How it fits together

```
Internet --HTTPS :8443 (Tailscale Funnel)--> Gatus 127.0.0.1:8090   public, read only
Tailnet  --HTTPS :443  (Tailscale serve)  --> Stonks 127.0.0.1:8001  private, unchanged

Gatus checks, every minute:
  127.0.0.1:8001/                       the web console
  127.0.0.1:8001/api/health             the API
  127.0.0.1:8001/api/status/components  every in-app part (token)
  127.0.0.1:11434                       the assistant model server
  127.0.0.1:8096/board                  the platform monitor (token)
  the market data vendor and Telegram   reachable from this PC
  its own public route and the app's tailnet route
```

The tool is [Gatus](https://github.com/TwiN/gatus) v5.38.0 (Apache-2.0): one program, one YAML file, history in SQLite, about 30 MB of memory. Only Gatus is on the internet. The app and its API stay on the tailnet.

## What the page shows

| Group | Parts |
|---|---|
| Status | All systems normal, No part is down, No update in progress |
| Console and API | Web console, API, Health checks, Private access |
| Data | Market data vendor, Market data allowance, Backfill, Data lake, Daily prices |
| Research | Lab queue, Scheduler |
| Trading | Daily tick, Safety halts, Broker connection, Reconciliation |
| Notifications | Telegram bot, Telegram service, Web push, Email |
| Assistant | Assistant, Assistant model server |
| Platform | State database, Backups, Backups off the machine, Public status page, Monitoring, Containers, Server resources, AI model server, Updates |

A part turns red only when the app reports it **down**. Degraded, unknown and not set up count as working. **All systems normal** turns red on anything less than fully working, so a degraded part is still visible.

Normal work never counts against a part:

- A paused backfill, or one waiting for tomorrow's data allowance, is working.
- A trading run, data update or broker check that has never run yet shows as not set up.
- Lateness counts trading days of the New York exchange calendar (`[status_board] calendar`), so weekends and exchange holidays are never late.
- The broker counts as down only while the market is open. Its nightly and weekend resets show as degraded.
- The vendor counts only connection, key and server failures. A delisted ticker or a used-up allowance is not an outage.
- A store that cannot be read (the data lake, the state database) shows down at once, never its last good state.

## In the console

Signed-in people do not need this page to learn that a part is down. `GET /api/status/outages` gives the parts that are down now, each with a plain sentence and since when, and the console shows one line for each (REQ-UX-RESIL-8). A probe opts in with `audience` in `src/stonks/app/status_board/probes/`: `everyone`, or `broker_books` for people with a broker portfolio. "Since" is the probe's own time when it knows one, else when this process first saw it down.

## Platform parts

The platform monitor (`stonks-monitor`) runs natively on Windows, outside the app and outside WSL, so it can still report when the containers or the WSL VM are down. Gatus polls its board on loopback, like the app's board.

| Part | Board key | Means |
|---|---|---|
| Monitoring | (the board answers) | The monitor itself. While it is down, the parts below show "No record", not down, and that time is not their downtime. |
| Containers | `containers` | Every container is running and healthy. `off` before Docker exists. |
| Server resources | `resources` | Processor, memory, disks and clock skew have room. |
| AI model server | `model_server` | The model server's process or container and the graphics card. |
| Updates | `updates` | Working when the last update went in or none waits. Paused, deferred or rolled back reads as degraded, which still passes. |

**No update in progress** (Status group) fails while the board says `updating`. When the console or API is down during an update, the verdict reads "Stonks is updating", not "Stonks is down". Only a monitor that answers can say so: if the monitor is silent too, the page says the app is down. Only Monitoring, Containers and Server resources send alerts (Telegram, the same chat as the API alert): the monitor holds each condition before it turns a part down, and turns a container problem into degraded while an update runs, so a down there is a critical fault. The AI model server, Updates and the update check never alert. Warnings go to admins through the app ([monitoring.md](monitoring.md#alerts)).

**The board contract.** `GET <monitor>/board` with `Authorization: Bearer <STONKS_MONITOR_TOKEN>`, under 1 s. The body has the app board's shape (`checked_at`, `overall`, `components` keyed as above, each with `name`, `group: "platform"`, `state`, `message`, `measured_at`, `age_seconds`, `refreshing`) plus a top-level `updating` boolean: true while a deploy, the drain or a restart for an update is under way. `state` is one of `up`, `degraded`, `down`, `off`, `unknown`; a part turns red only on `down`, and a missing key fails so a contract mismatch shows. Messages are fixed sentences with no figures, hosts, container names, paths or log text. `deploy/status/monitor-board.example.json` is the reference board, and the unit tests run every monitor check against it.

**Turning it on.** Add the monitor's token to the repo `.env` as `STONKS_MONITOR_TOKEN` (the monitor reads the same line) and restart the **Stonks status** task. Without it the five Platform parts and the update check stay off and `logs\run-gatus.log` says so, so the page never shows them red before the monitor exists. `install.ps1 -NoMonitor` keeps them off even with a token; `-MonitorUrl` changes the address (default `http://127.0.0.1:8096`).

## What the page never shows

The page is public, so every check hides its host, URL, port, conditions and errors, in the page and in its JSON API. Names and notices are plain words. The page never shows hostnames, IP addresses, ports, tickers, people, amounts, error text or quota numbers. Gatus talks to Stonks only on 127.0.0.1, and the app's status route needs a token.

## Files

| In the repo | What it is |
|---|---|
| `deploy/status/gatus.yaml` | Every check, group, alert, incident and the page title |
| `deploy/status/web/` | The page itself: `index.html`, `status.css`, `status.js`, `theme.js`, `manifest.json`, `parts.json` |
| `deploy/status/build-gatus.ps1` | Builds Gatus with the Stonks page in it and smoke-tests the build |
| `deploy/status/install.ps1` | Runs the build, copies the config, adds the task, publishes the page |
| `deploy/status/run-gatus.ps1` | Starts Gatus with its settings and restarts it if it stops |
| `deploy/status/tailscale-serve.ps1` | Publishes the page on port 8443, never touching 443 |

The install goes to `%LOCALAPPDATA%\StonksStatus` (`bin`, `config`, `data\gatus.db`, `logs`), never into the repo or `data\`.

## How it looks

The page is Stonks, not stock Gatus. It uses the console's ink bar with the Ticket lockup, Archivo and Martian Mono, the console's colour tokens in light and dark, and flat sections on an ink rule. It has no money colour: nothing on it is real money.

From top to bottom:

- **Verdict.** One band: "All systems normal", "Stonks is running with reduced service" (every part passed, but the app reports something degraded), "Partial outage" (naming the parts that are down), "Stonks is updating" (the console or API is away while the monitor reports an update), "Stonks is down" (the console or API does not answer), "Checks are late", "Checks did not load" or "Checking Stonks". The **Status** group feeds it and is never listed as parts.
- **Notices.** Active entries under `announcements`. `information` reads as planned work, `operational` as resolved.
- **Parts.** One section per group, in the order of `web/parts.json`. Each part shows working or down, its 30-day uptime and a bar of the last 30 days: a quiet green with no downtime, orange under 30 minutes down, red for 30 minutes or more, hatched with no record. Opening a part shows what it is, the last check, uptime for 24 hours, 7 days and 30 days, the days with downtime and, for parts checked directly, the response time. The address changes to `/endpoints/<key>`, so the link can be shared. While the console or API is down, the parts its board reports on show "No record", are left out of the group counts and do not count that time as downtime: their state is unknown, not down. When the checks are late, every pill turns neutral and shows the time of its last check.
- **Past incidents.** Archived announcements by day for 14 days, with runs of quiet days folded into one line. Older ones on request.
- **Footer.** The Gatus credit, the font licences and the visitor's time zone.

Every colour has a word and a glyph beside it. The page works at 360 px wide, with 44 px targets, keyboard and screen readers, forced colours and reduced motion.

**How it is built.** Gatus compiles its web folder into `gatus.exe`, so `build-gatus.ps1` builds the pinned Gatus source with its `web/static` folder replaced by `deploy/status/web` plus the console's fonts, licences, favicon and icons, copied from `web/public` at build time. The page reads only Gatus's public JSON API (`/api/v1/...`) on the same server. It loads nothing from any other site, and a Content-Security-Policy tag holds it to its own server. Every file in `deploy/status/web` is public.

**When it rebuilds.** `gatus.version` holds `v5.38.0+ui.<hash>`, a hash of the pinned versions and every staged file. Run `install.ps1` after changing anything in `deploy/status/web` or the console's fonts and icons: it rebuilds only when the hash changed. A change to `gatus.yaml` alone needs only `-ConfigOnly`.

**Smoke test and rollback.** The new build is started on 127.0.0.1:8091 with a one-check config while the running page keeps serving. It must serve the page (also on `/endpoints/<key>`), its script, styles, fonts, licences and the API. Only then does it replace `gatus.exe`; the previous binary stays as `gatus.prev.exe`. If the test fails, the new build is deleted and the running page is left alone. To go back: `pwsh -File deploy\status\install.ps1 -Rollback`.

**Adding a part.** Add the check to `gatus.yaml` and an entry to `web/parts.json` (group, a one-line public description, `board: true` for checks that read the console's board, and `responseTime: true` only for checks that probe something directly). A unit test fails when the two disagree.

## Install

Run in PowerShell 7 as your own user. It needs no admin rights and opens no window.

1. In the console, create an API token with only the `status_probe` scope. It reaches the status route and nothing else. Add it and your chat id to the repo `.env` (never to a tracked file):

   ```
   STONKS_STATUS_TOKEN=stk_...
   STONKS_STATUS_TELEGRAM_CHAT_ID=<your private chat id>
   ```

   `STONKS_TELEGRAM_BOT_TOKEN` is the bot the app already uses. The status route arrives with the app's next normal restart. Until then the in-app parts show down. Without a token the in-app checks stay off (the page shows only the console, API and outside checks) and `logs\run-gatus.log` says so; restart the **Stonks status** task after you add it.
2. Run:

   ```
   pwsh -NoProfile -File deploy\status\install.ps1
   ```

   It downloads Go (checked against a pinned SHA-256), fetches the pinned Gatus source (checked against the Go checksum database and a pinned hash), builds `gatus.exe` with the Stonks page in it, smoke-tests it on port 8091, deletes Go again, registers the hidden task **Stonks status** (current user, Limited) and starts it. The task runs at startup, signed in or not, when Windows lets a normal user register that; otherwise it runs at sign-in and the installer says so.
3. It then turns on Tailscale Funnel for port 8443. The page is at `https://<this PC>.<tailnet>.ts.net:8443/`.

Options: `-TailnetOnly` (no Funnel), `-SkipTailscale`, `-NoOllama`, `-NoMonitor`, `-MonitorUrl`, `-NoStart`, `-KeepToolchain`, `-BoardPath` (the app's status route), `-Rollback` (put the previous build back).

## Funnel

Funnel serves only ports 443, 8443 and 10000. The app keeps 443 on the tailnet, so the status page uses 8443. The script always passes `--https=8443`: without it, Tailscale uses 443 and would put the app on the internet. It checks the 443 route before and after and stops if anything changed.

If Funnel is not enabled for the tailnet, the script prints the link to approve it and serves the page on the tailnet only meanwhile. To enable it yourself, open the [access controls](https://login.tailscale.com/admin/acls/file), add the `funnel` node attribute (the page offers a button), save, and run `deploy\status\tailscale-serve.ps1` again.

To take the page off the internet: `pwsh -File deploy\status\tailscale-serve.ps1 -Remove`.

## Everyday use

- **Add an incident.** Add an entry under `announcements` in `gatus.yaml` (`outage`, `warning`, `information` or `operational`), then run `install.ps1 -ConfigOnly`. Gatus reloads it in seconds. Set `archived: true` when it is over and it moves to past incidents.
- **Plan maintenance.** Add a `maintenance` window (it mutes alerts) and an `information` notice.
- **Add a check.** Add an entry under `endpoints` with `ui: *public-ui`. A new in-app part is one more `<<: *status-board` entry naming its key.
- **Alerts.** A few root checks send Telegram messages to your private chat: the API, the vendor, the public route and "No part is down" (which also fires when the status token is refused). A dead app sends two messages, not one per part. Without a bot token or chat id, Gatus keeps checking and sends nothing.
- **Logs.** `%LOCALAPPDATA%\StonksStatus\logs`.

## Limits

- The page runs on the same PC as the app. If the PC is off, the page is gone too, and the page says so.
- If Windows refused the startup task, the page starts only once you sign in. After a reboot with nobody signed in, the public address answers with a Tailscale error until then.
- Gatus has no three-state parts (only working or not) and keeps up to 30 days of uptime, not 90.
- The 30-day bars come from each part's up and down events, so a day before the first check shows as no record. Planned maintenance windows are not in Gatus's API: post an `information` announcement so the page shows them.
- There is no email subscribe. A "Get updates" button can link to a public Telegram channel later (`ui.buttons`).
