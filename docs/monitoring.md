# Platform monitoring (stonks-monitor)

`stonks-monitor` watches the machine Stonks runs on: CPU, RAM, disks, the GPU, the WSL VM, the containers, the VM clock, log errors and the auto deployer. It runs outside the app, so it keeps working and says so when the app, Docker or the VM is down. It only reads. It never starts, stops or restarts anything.

The code is `src/stonks/platform_monitor/`. The Windows install is `deploy/monitor/windows/`.

```mermaid
flowchart LR
  gatus[Gatus status page] -->|token| board[/board/]
  app[Console Platform tab] -->|token| detail[/detail, /history, /logs/]
  subgraph mon[stonks-monitor 127.0.0.1:8096]
    board
    detail
    col[collector] --> hist[(history.sqlite, 7 days)]
  end
  col --> host[host: psutil]
  col --> gpu[GPU: NVML or nvidia-smi]
  col --> logs[native log files]
  col --> dep[deployer state.json]
  col --> bridge[monitor-bridge :8097 in the VM]
  bridge --> proxy[socket proxy, GET only] --> docker[(Docker)]
```

## Sources

Each source is one module in `platform_monitor/sources/` behind the `ResourceSource` seam. A new source is one new module; nothing else is edited.

| Source | Reads | Off when |
|---|---|---|
| `host` | CPU, RAM available, swap, free space per disk, the WSL VM process (`VmmemWSL` or `vmmem`), named native programs, the monitor's own memory | never |
| `gpu` | use, VRAM, temperature and power per card (NVML, else `nvidia-smi` with no window) | `gpu = "off"`, or no NVIDIA driver with `gpu = "auto"` |
| `containers` | per container of the `stonks` compose project: state, health, CPU, RAM against its limit, network and disk rates, restarts, crash loops (an exit with code 0 or 75, a drained restart, is never a crash), OOM kills | no `bridge_url` |
| `clock` | VM time minus Windows time, from the `Date` header of the bridge's `/health` (good to about half a second) | no `bridge_url` |
| `logs` | ERROR and WARNING counts over 5 minutes and a redacted tail of the last 200 lines, per native log file | no `log_files` |
| `deploy` | the auto deployer's phase: draining, backing up, swapping, gate or rolling back counts as "updating" | no `deploy_state_path` |

Every source runs on its own interval in a small thread pool. A source that hangs past `source_timeout_seconds` is reported as failed and the others keep reading.

Log files are opened, read from where the last pass stopped and closed again, so the app can still rotate them. A new file is read from its last 64 KB only.

## Routes

All on `127.0.0.1:8096`. Only GET. Everything but `/health` needs `Authorization: Bearer <STONKS_MONITOR_TOKEN>`. With no token set those routes answer 503: the board is never served open.

| Route | Answer |
|---|---|
| `GET /health` | `{"status": "ok"}` |
| `GET /board` | the coarse board for the status page, in the shape of the app's `GET /api/status/components` |
| `GET /detail` | every reading, and why each part has its state |
| `GET /alerts` | active and recently cleared alerts: key, level, title, sentence, start and clear times, plus `updating` |
| `GET /history?key=host.cpu_pct&hours=24` | up to 500 averaged points; without `key`, the list of keys |
| `GET /logs?file=app&level=error&limit=200` | the redacted tail of a native log file |
| `GET /page` | the tailnet fallback page (HTML), see below. No token: the tailnet login decides |

Container logs are not served here: Dozzle shows them to tailnet admins.

### The board

The status page (`deploy/status`, [status-page.md](status-page.md)) reads `/board`. It has the app board's shape plus a top-level `updating` flag, true while the deployer drains, backs up, swaps, gates or rolls back. Each part is `up`, `degraded`, `down`, `off` or `unknown`, in group `platform`, with a fixed sentence per state. The board never carries a figure, a service name, a host, a path or log text (a test bans them).

| Key | Name | Down when |
|---|---|---|
| `containers` | Containers | an expected service has no running, healthy container for 3 minutes, a crash loop (3 crashes in 10 minutes), an OOM kill in the last 10 minutes, the bridge silent for 3 minutes, or the VM gone once `vm_expected` is set |
| `resources` | Server resources | free disk under 10% for 5 minutes, or clock skew over 30 s for 2 minutes; a watched disk that cannot be read is degraded |
| `model_server` | AI model server | the model server (`model_server_process` natively or `model_server_service` in compose) runs nowhere for 3 minutes, the GPU does not answer three reads in a row, or is over 95 C for a minute |
| `updates` | Updates | the deployer's phase is `failed_down`; paused, deferred, rolling back or a deployer that stopped reporting is degraded. It counts as silent after 15 minutes without a new `state.json` (`deploy_state_fresh_seconds`), or 1 to 7 hours inside a long step such as a build |
| `monitoring` | Monitoring | no collection pass finished in the last 2 minutes |

While the deployer is updating, a container or model server problem shows `degraded`, never `down`.

## The console Platform tab

System > Dashboard > Platform (`/health/platform`) shows admins what the app runs on. It needs `platform.read`: an admin in a signed-in browser, never an API token.

- **Parts**: each platform part with its state and the reasons, worst first.
- **Server**: CPU, RAM used and free, the WSL VM's memory, free space per disk, each GPU (use, memory, temperature) and the VM clock skew, with 6 hours of trend under each figure. Named native programs (Ollama, Gatus) with their memory.
- **Services**: every container: state and health, CPU with its trend, RAM against its limit, starts in 24 hours, the image digest, and in the row detail network and disk rates and the last exit code.
- **Logs**: errors in the last 5 minutes over every watched file, and the last 200 lines of one file (errors, warnings or all), redacted.

Nothing on the tab changes anything. There is no restart or stop button: a restart there would skip the drain.

The app reads the monitor's token routes on loopback (`GET /api/platform`, `/api/platform/history`, `/api/platform/logs`, [api/rest.md](api/rest.md)). Set the same token for the app as for the monitor:

| Setting | Where | Default |
|---|---|---|
| `STONKS_MONITOR_TOKEN` (or `STONKS_MONITOR_TOKEN_FILE`) | the app's environment or `.env` | unset: the tab says the monitor is not connected |
| `[platform] monitor_url` (env `STONKS_MONITOR_URL`) | `config/*.toml` | `http://127.0.0.1:8096` |
| `[platform] timeout_seconds`, `cache_seconds`, `spark_hours` | `config/*.toml` | 2 s, 10 s, 6 h |

The tab never fails because of the monitor. A monitor that is not set up, silent or refusing the token shows as a plain sentence with what to do, and each read waits at most `timeout_seconds`. The app redacts log lines again on top of the monitor's own redaction.

## The tailnet fallback page

When the app is down the console is too. The monitor serves the same detail as one plain page at `GET /page` for named tailnet admins:

1. Name the logins in `config\monitor.toml`: `fallback_logins = ["you@github"]`. While the list is empty the page is off (404).
2. Publish the monitor on the tailnet only: `tailscale serve --bg --https=8444 http://127.0.0.1:8096`. Never use Funnel for it.
3. Open `https://<pc>.<tailnet>.ts.net:8444/page`.

`tailscale serve` adds the `Tailscale-User-Login` header, and the page answers only a login on the list (403 otherwise). Anything on the PC itself can send that header too, which is why the page, like every route of the monitor, holds no secret: no token, no host path, log lines redacted and escaped. The page has no script (its content security policy allows none), reloads itself every 30 seconds (`fallback_refresh_seconds`) and has no button that changes anything.

## Alert levels

Every level has a trigger, a clear level and a hold time, so no rule is one-sided and a spike never flips a state. The defaults:

| Metric | Degraded: trigger, clear, hold | Down: trigger, clear, hold |
|---|---|---|
| Free disk, % | under 15, back over 17, 10 min | under 10, back over 12, 5 min |
| RAM available, GB | under 1.0, back over 1.5, 10 min | none (a warning only) |
| CPU, % | over 95, back under 85, 15 min | none |
| VRAM used, % | over 95, back under 90, 10 min | none |
| GPU temperature, C | over 85, back under 80, 5 min | over 95, back under 88, 1 min |
| Clock skew, s | over 2, back under 1, 5 min | over 30, back under 10, 2 min |
| Container RAM, % of limit | over 90, back under 80, 10 min | none |
| Errors in one native log, per 5 min | over 20, back under 5, 5 min | none |
| Hours until a disk reaches 10% free | under 72, back over 120, 30 min | none |

Calibrate the RAM levels on a week of history before relying on them: the owner PC often sits near 2 GB free. Change them under `[thresholds.<metric>]` in `monitor.toml`. A down level makes its part down, and a down Containers or Server resources part pages (see Alerts), so add one only for a real emergency.

## Alerts

The monitor turns the levels into alerts, each with a start time and, once it is over, a clear time. Two routes, so a critical alert still arrives when the app is dead:

```mermaid
flowchart LR
  mon[stonks-monitor] -->|/board: a part down| gatus[Gatus] -->|Telegram| admin[Admins]
  mon -->|/alerts: warnings| job[app job platform_alerts, every 5 min] -->|notify routing| admin
```

| Level | Route | Alerts |
|---|---|---|
| critical | the status page (Gatus) to Telegram, after 3 failed checks | the monitor silent or stuck; a service with no running, healthy container for 3 minutes; a crash loop; an OOM kill; the container bridge silent; the WSL VM gone; a disk under 10% free; the VM clock over 30 s off |
| warning | the app's `platform_alerts` job to every admin (push, Telegram, mail as each admin set them, category `system`) | low host RAM; a container over 90% of its memory limit; a disk under 15% free; a watched disk that cannot be read for 3 minutes; the deployer silent for 3 minutes past its limit; a disk on course to reach 10% free within 3 days (a line fitted to the last 24 hours, once 6 hours of history exist); VRAM over 95%; the GPU over 85 C; over 20 errors in a native log in 5 minutes; the VM clock over 2 s off; the newest backup older than `[status_board] backup_late_hours` (26 h) |

Critical alerts are exactly the conditions that turn Containers or Server resources down, and only those two parts and Monitoring page (a test checks both sides). The AI model server and Updates parts never page: the deployer sends its own update notices.

The app job sends each warning once per episode: its dedupe key carries the start time, so a warning that stays is never repeated and one that comes back after clearing is new. When a sent warning clears, admins get one "Back to normal" note. The backup warning is sent once per newest backup, while a scheduled backup job is on.

Deploy-aware: while the deployer drains, backs up, swaps, gates or rolls back, a container that is gone, restarting or not answering raises no alert (the board says "updating"), and the app job sends nothing. An OOM kill still counts.

The job is `[platform_alerts]` in the app settings: `enabled` (default on), `monitor_url` (env `STONKS_MONITOR_URL`, default `http://127.0.0.1:8096`; from a container, the host's loopback under mirrored networking or `http://host.docker.internal:8096`), `timeout_seconds` and `backup_warning`. It reads the token from `STONKS_MONITOR_TOKEN` or `STONKS_MONITOR_TOKEN_FILE`, and skips with no token or a silent monitor (Gatus pages for a silent monitor). Monitor alerts kept after they clear: 24 hours, and only in memory, so a monitor restart forgets them.

## monitor-bridge

The bridge is `stonks.ops.monitor_bridge`, in the compose `monitoring` profile ([deploy.md](deploy.md)). It reads Docker through the read-only socket proxy and never calls `docker inspect`. The monitor uses its `GET /containers` (list, health and start, exit and OOM counters) and `GET /stats`, and the `Date` header of `GET /health` for the clock. The bridge counts events since it started; the monitor turns the increase between two reads into dated events. When the bridge has `MONITOR_BRIDGE_TOKEN_FILE` set, put the same value in `STONKS_MONITOR_BRIDGE_TOKEN` (environment or `.env`).

## Install on Windows

```powershell
pwsh -NoProfile -File deploy\monitor\windows\install.ps1 -NewToken
```

It needs no admin rights and opens no window:

- builds a small venv in `%LOCALAPPDATA%\StonksMonitor\venv` from the pinned `requirements.txt` (psutil, pydantic, nvidia-ml-py; no app libraries);
- copies the package to `app\`, checks the settings on the new copy first, then swaps it in;
- writes `config\monitor.toml` from `monitor.example.toml` the first time, never after;
- with `-NewToken`, adds `STONKS_MONITOR_TOKEN` to the main checkout's `.env` if it is missing, without showing it;
- registers the hidden task `Stonks monitor` (`pythonw.exe`, current user, at startup when Windows allows it, else at sign-in) and checks `/health`.

`-DryRun -InstallDir <scratch folder>` builds and checks everything and prints one reading, but registers nothing. `-Remove` unregisters the task and keeps the files.

History lives in `data\history.sqlite` under the install folder, never under the Stonks data folder: 7 days, at most 64 MB. Logs are `logs\monitor.log`, JSON lines, 5 MB x 3.

`python -m stonks.platform_monitor once --config <file>` prints one full reading from a console, for a manual check.

## Targets

The service levels (trading run, price update, availability, alerts) and their error budgets are measured inside the app, not by this watcher. See [slo.md](slo.md).

## Cost

Measured on the owner PC: about 78 MB working set and 54 MB private memory, under the 300 MB budget for all monitoring parts. The process imports only the standard library, psutil, pydantic and NVML (a test checks it), so a bad app release cannot break its watcher.

## Limits

- Per-container VRAM is not measured: on WSL2 the GPU is read for the whole card.
- Whether psutil can read the memory of `VmmemWSL` without admin is not proven; when it cannot, the VM shows as found but unread.
- Before the VM and the bridge exist, the Containers part is `off` and the clock skew is not read.
- The bridge's event counters start at zero when it restarts, so a crash loop that spans a bridge restart is counted from the restart on.
