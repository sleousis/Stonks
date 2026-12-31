# Container environment: secret files, limits and paths

How the app reads secrets, memory limits and stored paths when it runs in a container. The settings work the same in a native install.

## Which `.env` is read

Every entry point loads at most one file. A variable that is already set wins over it.

| The code runs from | File it loads |
|---|---|
| A checkout or a release folder (`src/stonks` next to a `pyproject.toml`) | `.env` at that root |
| An installed copy in a virtual environment | `.env` in the folder that holds the environment (`/app` in the image) |
| Anywhere, with `STONKS_ENV_FILE=<path>` set | That file and no other. A missing file stops the start with exit code 2 |

- A `.env` in the working folder or in a folder above the root is never loaded. A git worktree inside a checkout does not see the checkout's `.env`, so give it its own, or set `STONKS_ENV_FILE`.
- When a `.env` above the root is left alone and `STONKS_DATA_DIR` is not set, the start says so in one line on stderr.
- With no file and no `STONKS_DATA_DIR`, the data folder is the one in `config/default.toml`: `data` under the working folder. A relative `STONKS_DATA_DIR` also counts from the working folder, so use a full path if you run `stonks` from other folders.
- The home PC launcher (`run-app.ps1`) and Compose read their own env file and hand the app its variables. They need nothing here.

## Secrets from files

Every entry point (`stonks ...`, `stonks serve`, the `python -m stonks.*` tools) starts by loading `.env` as above, then reads secret files:

| You set | The app sets |
|---|---|
| `EODHD_API_KEY_FILE=/run/secrets/eodhd_api_key` | `EODHD_API_KEY` from that file |

- Works for every secret in `ENV_ONLY_SECRETS` (`src/stonks/config.py`) plus `STONKS_MCP_TOKEN`, `STONKS_LAB_WORKER_TOKEN` and `STONKS_NOTIFY_WEBHOOK_URL`. `STONKS_MONITOR_TOKEN` is in `ENV_ONLY_SECRETS`, so the app's `platform_alerts` job can read it from a file too. The list is `FILE_SECRETS` in `src/stonks/env_secrets.py`.
- A trailing newline is dropped. An empty or unreadable file stops the start with a message that names the variable and the path, never the value.
- Setting both `NAME` and `NAME_FILE` to different values stops the start. An empty `NAME` counts as unset.
- `STONKS_SECRET_KEY_FILE` (a key ring file for `stonks.security`) still works as before.

Why: `docker inspect`, the Docker API and log viewers show a container's environment. With files, the environment holds only paths.

### The leak check

`tools/secret_leak_check.py` starts the image with a fresh set of fake secrets as files, checks that the fake API token signs in, then fails if any fake value appears in `docker inspect` or `docker logs`. CI runs it on every image build:

```bash
python tools/secret_leak_check.py run --image stonks:ci
python tools/secret_leak_check.py scan stonks-api-1 --secrets-dir ./secrets   # running containers
```

For `scan`, the folder holds one file per secret, named after the variable in lower case (`stonks_api_token`).

## DuckDB limits

The lake's DuckDB takes its memory cap, spill folder and threads from the environment. Unset means the app's default cap (the smaller of 12 GiB and 40% of RAM), DuckDB's own spill folder (`<lake>.tmp` next to the lake file) and every core.

| Variable | Example | Meaning |
|---|---|---|
| `STONKS_DUCKDB_MEMORY_LIMIT` | `6GB` | DuckDB's `memory_limit`. Units B, KB, MB, GB, TB, KiB, MiB, GiB, TiB. |
| `STONKS_DUCKDB_TEMP_DIRECTORY` | `/data/tmp/duckdb` | Where DuckDB spills when a query needs more than the cap. |
| `STONKS_DUCKDB_THREADS` | `8` | DuckDB's `threads`, 1 or more. |

A malformed value stops the lake from opening, with a message that names the variable. Set the memory cap below the container's `mem_limit`, so DuckDB spills before the kernel kills the container.

## Temporary files

When `TMPDIR` is set, the app creates that folder at start. Python ignores a `TMPDIR` that does not exist and falls back to `/tmp`, which in a container is memory and counts against its limit. Set `TMPDIR=/data/tmp` for the api.

## The assistant's model endpoint

`STONKS_AI_BASE_URL` sets `[assistant] base_url` and wins over the TOML value (`STONKS_ASSISTANT_BASE_URL` wins over both, see [assistant.md](assistant.md)) (an admin's console override still lays over both). Examples: `http://model-server:11434/v1` with the Compose `ai` profile, `http://host.docker.internal:11434/v1` for Ollama on the host.

## The platform monitor

The console's Platform tab reads the native platform monitor ([monitoring.md](monitoring.md#the-console-platform-tab)). Give the app `STONKS_MONITOR_TOKEN` (or `STONKS_MONITOR_TOKEN_FILE`), the monitor's own token. In a container, `STONKS_MONITOR_URL` points at the monitor on the host's loopback (`http://127.0.0.1:8096` with mirrored networking).

## Stored paths across Windows and Linux

Rows written on Windows may hold `C:\...\artifacts\mom_1` or `mom_1\versions\v2`. On Linux neither is a usable path. The registry reads both spellings on both systems (`resolve_stored_path` in `src/stonks/core/paths.py`):

1. A relative path joins under the artifacts folder, split on `/` and `\`.
2. An absolute path maps to its part after the last folder named like the artifacts folder (any case), when that exists.
3. Else to its last name under the artifacts folder, when that folder exists.
4. Else to itself, when it is absolute on this system and exists.

Nothing is rewritten in the database, so the same rows still work after a move back.

## Owners of running rows

A running tick or data update names the process that owns it: `"<host>:<pid>@<start>"`. `<start>` is when that process started (kernel boot id and start tick on Linux, creation time on Windows). A container restarted with a fixed hostname hands out the same small pids again; with the start recorded, a new process with an old pid is never taken for the owner, so the row is closed as interrupted at once. Rows written before this read as `"<host>:<pid>"` and fall back to the pid alone.
