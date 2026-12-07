# Runbook: move the PC app back from Compose

Use this when the Compose app in the WSL distro `stonks` has to go back to the native app. The move in: [pc-compose-cutover.md](pc-compose-cutover.md). Background: [../deploy.md](../deploy.md#home-pc-with-compose).

Two rules hold in every case:

- **One writer.** The container and the native app never run at the same time. Two would mean two schedulers, two Telegram pollers and two writers on different copies of the data.
- **Never overwrite the frozen folder.** `C:\Git\Stonks\data\eodhd` stays as it was at the cutover for 14 days.

## First hour after the cutover

Going back loses everything the container wrote since the cutover (orders, fills, jobs, chat). The owner agrees before you start.

1. Drain the container app, then stop it: `docker compose stop api` (it drains within the 12 minute grace).
2. Check it is gone: `docker compose ps` shows no running `api`, and port 8001 is free.
3. Delete `C:\Git\Stonks\data\control\retired-native`.
4. Enable the `Stonks app` task or the WinSW service, whichever ran the app before, and start it. It runs on the frozen folder.
5. Check: ready probe, the console, Gatus green, Telegram answers once.
6. Delete `control\hold` and resume the deployer with `runner = "task"`.

## Later (from the second day)

The container's data is now newer than the frozen folder. Bring it back as a new folder.

1. Drain and stop the containers: `docker compose stop`.
2. Make a new folder `C:\Git\Stonks\data\eodhd-from-wsl`, seeded from a copy of the frozen folder (never the frozen folder itself).
3. Copy the WSL data out with `tar` (one archive on `E:`, then unpack on Windows), not file by file over `/mnt/c`. Include `lake.duckdb` with its `.wal`, `state.sqlite` with `-wal` and `-shm`, `artifacts/` and `bars/`.
4. Do not convert anything on the way. The image and the native checkout are the same sha.
5. Verify as in cutover step 13: manifest compare of `bars/`, both databases open with `PRAGMA integrity_check` = `ok`, row and bar counts match `stonks db info` taken in the container before step 1.
6. Delete `control\retired-native`. Set `runner = "task"` in `deploy.toml`.
7. Point `STONKS_DATA_DIR` in `run-app.ps1` at `C:/Git/Stonks/data/eodhd-from-wsl`.
8. Enable and start the `Stonks app` task, and run the checks from "First hour" step 5.
9. Leave the distro and its data alone until the native app has run one full trading day. Removing the distro (`wsl --unregister stonks`) needs the owner's yes.

## Model server only

If only the Ollama move goes wrong: `docker compose stop model-server`, then start the native `Ollama server` task. Never run both with a model loaded: the 10 GB card cannot hold two.
