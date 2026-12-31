# Deploy

How to run Stonks on one small always-on machine for several traders: create the server, set secrets, deploy, update, roll back, back up, restore and monitor. Covers Phases 12.7 to 12.9, 14.1 to 14.10, 19.4 and 20.6 of the [roadmap](roadmap.md). Sizes and costs: [capacity.md](capacity.md).

## Pick where to run

Two choices, one stack. Both use the same image and the same `deploy/compose.yaml`. A third, the simplest, runs `stonks serve` straight from a checkout on a Windows PC with no Docker: see [Local PC without Docker](#local-pc-without-docker). Stonks 1.0.0 runs that way on the owner's PC.

The owner's PC moves to Compose inside a WSL distro (owner decision 2026-12-07, CTR1 in [requirements/decisions.md](requirements/decisions.md)): see [Home PC with Compose](#home-pc-with-compose). Until the cutover the native app keeps running as it does today.

| | Cloud VM | Home server |
|---|---|---|
| Machine | A rented VM (Hetzner, DigitalOcean and others) | A mini PC or your own PC |
| Cost | About 6 to 15 EUR a month | The hardware once, plus power |
| Uptime | The provider keeps it on | You keep it on (UPS, auto start) |
| Access | Tailscale, or public HTTPS with a domain | Tailscale only |
| AI model server | Needs a large, costly VM | Fits a PC with spare RAM or a GPU |
| Guide | [Cloud VM guide](#cloud-vm-guide) | [Local home server guide](#local-home-server-guide) |

Pick the cloud when you want no hardware to look after. Pick a home server when you have a spare machine, want the AI assistant on your own model, or want the data at home. Either way, backups go off the machine.

## The picture

```mermaid
flowchart LR
  subgraph tailnet["Tailscale tailnet (private)"]
    T1[Trader laptop]
    T2[Trader phone]
  end
  subgraph vm["Cloud VM (Ubuntu, Docker)"]
    C[Caddy :443<br/>HTTPS]
    A[api<br/>stonks serve<br/>REST + console]
    S[scheduler<br/>python -m stonks.scheduling]
    W[lab-worker, optional<br/>python -m stonks.lab.offload]
    V[("data volume /data<br/>lake, Parquet bars,<br/>state, artifacts")]
    C --> A
    A --- V
    S --- V
    W --- V
  end
  T1 --> C
  T2 --> C
  GH[GitHub Actions] -- SSH over tailnet --> vm
  GHCR[(GHCR image)] -. docker pull .-> vm
  V -. nightly restic, encrypted .-> B[(Backblaze B2 /<br/>Cloudflare R2)]
  HC[healthchecks.io] -. dead-man pings .- vm
```

- **One image** (`Dockerfile`) holds the API, the built console and the scheduler. It runs as a non-root user (uid 10001).
- **Compose** (`deploy/compose.yaml`) runs `api` and `caddy`, plus `scheduler` and the optional services behind profiles (see [Profiles](#profiles)). Everything the app writes lives on one volume, `/data`, which sits on an attached block volume on the host (`/srv/stonks/data`).
- **Private access** is the default: the server has no public port. Traders join the tailnet. Public HTTPS with Let's Encrypt is one setting away.

| File | Purpose |
|------|---------|
| `Dockerfile`, `.dockerignore` | Multi-stage build: Node builds the console, uv installs the package, slim runtime with a healthcheck on `/api/health/live`. Compose waits for `/api/health/ready` before Caddy and the scheduler start. |
| `deploy/compose.yaml` | `api` and `caddy`, plus profiles for `scheduler`, `lab-worker`, `restic` (backup), the IB Gateways, the model server, `migrate`, `monitoring` and `dozzle`. |
| `deploy/compose.pc.yaml` | The owner's PC overlay: loopback port 8001, Berlin time, init, limits, no Caddy and no scheduler service, the GPU for the model server. [Home PC with Compose](#home-pc-with-compose). |
| `deploy/pc/` | The PC's `.wslconfig` and Compose settings examples, and the systemd timers for the nightly backup, the monthly restore test and the daily log pruning. |
| `deploy/ibkr/` | The IB Gateway guide and the folder for its secret files (never committed). |
| `deploy/compose.tailscale.yaml` | Lets Caddy get its `*.ts.net` certificate from Tailscale. |
| `deploy/Caddyfile` | HTTPS, security headers (the Content-Security-Policy too, see [security.md](security.md#content-security-policy)), reverse proxy to the API. It passes the real `Host`, and the API answers only `STONKS_DOMAIN` (Compose sets `STONKS_API_ALLOWED_HOSTS`, see [security.md](security.md#allowed-hosts)). |
| `deploy/.env.example` | Every setting and secret the app needs (placeholders). The app containers get this file. |
| `deploy/backup.env.example` | The backup and host-check secrets (placeholders). Only the `restic` container and the host scripts get this file. |
| `deploy/cloud-init.yaml` | First-boot setup: users, Docker, firewall, automatic updates, data volume, Tailscale. |
| `infra/terraform/hetzner/` | Creates the server, firewall and volume on Hetzner Cloud. |
| `deploy/scripts/deploy.sh`, `rollback.sh` | Deploy with snapshot, migrations, health check and automatic rollback; manual rollback. |
| `deploy/scripts/data-folder.sh` | Takes and restores the snapshots, inside a helper container. The scripts call it. |
| `deploy/scripts/migrate-backup-env.sh` | Moves the backup secrets from an old single `.env` into `backup.env`. |
| `deploy/backup/` | `backup.sh` (nightly), `restore-test.sh` (monthly), `restore.sh` (disaster). |
| `deploy/monitor/check-host.sh` | Disk, memory, load and container checks every 5 minutes. |
| `deploy/crontab` | The schedule for the three jobs above. Installed by every deploy. |
| `.github/workflows/release.yml`, `deploy.yml` | Build and publish on a tag; deploy over SSH. |

## Profiles

A plain `docker compose up -d` starts only the core. Profiles add the rest. Turn them on with `COMPOSE_PROFILES` in `deploy/.env` (comma separated) or with `--profile` on the command line.

| Profile | Adds | Memory | Notes |
|---------|------|--------|-------|
| none (core) | `api`, `caddy` | about 0.5 GB | Always on |
| `scheduler` | `scheduler` | about 0.2 GB | The daily loop and `broker_health`. On in the example `.env` |
| `lab-worker` | `lab-worker` | 3 GB limit (`STONKS_LAB_WORKER_MEMORY`) | [10. Lab offload](#10-lab-offload) |
| `backup` | `restic` | small, one-shot | `docker compose --profile backup run --rm restic ...` |
| `ibkr-paper` | `ib-gateway-paper` | 1 GB | [IB Gateway](#ib-gateway) |
| `ibkr-live` | `ib-gateway-live` | 1 GB | [IB Gateway](#ib-gateway) |
| `ai` | `model-server` (Ollama) | 8 GB limit (`STONKS_AI_MEMORY`) | [AI model server](#ai-model-server) |
| `migrate` | `migrate` | one-shot | `docker compose run --rm migrate` runs `stonks db init` |
| `monitoring` | `socket-proxy`, `monitor-bridge` | 64 MB each | Container state for the status page, on `127.0.0.1:8097`. [Monitoring the containers](#monitoring-the-containers) |
| `dozzle` | `dozzle` | 96 MB | Optional raw log viewer on `127.0.0.1:8095`, tailnet admins only |

`compose.tailscale.yaml` is not a profile. It is an overlay file that lets Caddy get its `*.ts.net` certificate from the host's Tailscale. Add it with `COMPOSE_FILE=compose.yaml:compose.tailscale.yaml`.

Example for a home server with paper trading and the assistant:

```dotenv
COMPOSE_PROFILES=scheduler,ibkr-paper,ai
```

## Cloud VM guide

The numbered sections below are the cloud path, start to finish:

1. Create the VM with Terraform (`infra/terraform/hetzner/`) or by hand with `deploy/cloud-init.yaml` (section 1).
2. Set the secrets in `deploy/.env` and in GitHub (section 2).
3. Deploy with a tag. GitHub Actions ships every release (sections 3 to 5).
4. Back up off the server, test restores and monitor (sections 6 to 8).
5. Pick the access mode: Tailscale (the default, no open port) or [public mode](#public-mode-no-tailscale) with a domain and Let's Encrypt. In Tailscale mode set `STONKS_BIND_IP` in `deploy/.env` to the server's tailnet address (`tailscale ip -4`). Otherwise Caddy binds `0.0.0.0`, and only the provider firewall keeps ports 80 and 443 off the internet.

A home server uses much of it too. Sections 2, 6, 7, 8 and 10 apply as written.

## 1. Create the server

Pick one. Both give the same result.

### With Terraform (Hetzner example)

You need: a Hetzner Cloud project and an API token (read/write), [Terraform](https://developer.hashicorp.com/terraform/install), two SSH key pairs (yours, and one for CI), and a Tailscale auth key ([deploy/tailscale/README.md](../deploy/tailscale/README.md), steps 1 to 4).

```bash
ssh-keygen -t ed25519 -f ~/.ssh/stonks_deploy -C github-actions-deploy -N ""   # CI key
cd infra/terraform/hetzner
cp terraform.tfvars.example terraform.tfvars      # fill in the two public keys
export TF_VAR_hcloud_token=...                     # never in a file
export TF_VAR_tailscale_auth_key=tskey-auth-...    # private mode
terraform init
terraform apply
```

The server boots, runs `cloud-init` (about 3 minutes) and appears in your tailnet as `stonks`. Rebuilding it from scratch is `terraform destroy && terraform apply` plus a deploy and a restore (section 7).

Terraform state contains the Tailscale key and server details. Keep it on your machine or in an encrypted remote backend. It is gitignored.

### By hand (any provider)

1. Create an Ubuntu 24.04 VM with 2 vCPU and 4 GB RAM, and attach a 20 GB block volume.
2. Open `deploy/cloud-init.yaml`, replace the five placeholders (see its header), and paste it as **user data**. Use the volume's device path (for example `/dev/disk/by-id/scsi-0DO_Volume_stonks`) for `volume_device`.
3. In the provider's firewall, allow **no inbound traffic** (Tailscale) or only SSH from your IP (public mode). Docker publishes ports past `ufw`, so the provider firewall is the real guard.

### Check the server

```bash
ssh admin@stonks          # over Tailscale (MagicDNS name)
cloud-init status         # "done"
docker version && gh --version && ls -ld /srv/stonks/data /opt/stonks/deploy
```

## 2. Set the secrets

### On the server

```bash
# from your checkout of the repo
scp deploy/.env.example deploy@stonks:/opt/stonks/deploy/.env
ssh deploy@stonks 'chmod 600 /opt/stonks/deploy/.env'
ssh -t deploy@stonks 'nano /opt/stonks/deploy/.env'
scp deploy/backup.env.example deploy@stonks:/opt/stonks/deploy/backup.env
ssh deploy@stonks 'chmod 600 /opt/stonks/deploy/backup.env'
ssh -t deploy@stonks 'nano /opt/stonks/deploy/backup.env'
```

In `.env`, fill in at least `STONKS_IMAGE` (`ghcr.io/<owner>/<repo>`, lower case), `STONKS_DOMAIN` (the API refuses requests for any other name), `STONKS_SECRET_KEYS` (needed to sign in), `EODHD_API_KEY` and the app's `HC_PING_*` URLs. In `backup.env`, fill in the `RESTIC_*` and `AWS_*` backup values and the `HC_PING_BACKUP`, `HC_PING_RESTORE_TEST` and `HC_PING_HOST` URLs.

Secrets live **only** in these two files. They are never baked into the image and never committed.

A container can also take each secret from a file instead (`<NAME>_FILE`), so no secret value sits in its environment where `docker inspect` shows it. See [container-env.md](container-env.md).

### Why two files

Compose hands `.env` to every app container (api, scheduler, lab-worker). If one of them were broken into, the attacker could read every value in it. So the backup secrets sit in `backup.env`, which only the `restic` container and the host scripts read. With the restic password and the bucket keys, an attacker could read or delete the off-server backups, the one copy you need after an attack.

### Upgrading from a single .env

Older installs kept the backup secrets in `.env`. `deploy.sh`, `backup.sh`, `restore.sh` and `restore-test.sh` still work that way, but they warn on every run. To move:

```bash
cd /opt/stonks/deploy
./scripts/migrate-backup-env.sh      # moves the backup lines into backup.env (chmod 600)
docker compose up -d                 # recreates the app containers without them
```

It moves only the backup keys and leaves every other line alone. It is safe to run twice, and it never deletes the only copy of a secret:

- If you already copied `backup.env.example` to `backup.env`, its empty and placeholder lines take the values from `.env`.
- A key with the same value in both files is removed from `.env`.
- A key with two different real values stays in both files. The script names it and exits with an error. Pick the right value, put it in `backup.env`, delete the line from `.env` and run it again.

Until you migrate, an empty or placeholder line in `backup.env` does not hide the value in `.env`, so backups keep running. The scripts read `.env` the way Compose does, with quotes and ` #` comments. Then check that `docker compose exec api env | grep RESTIC` prints nothing.

### In GitHub (Settings > Secrets and variables > Actions)

| Name | Kind | Value |
|------|------|-------|
| `DEPLOY_HOST` | secret | `stonks` (Tailscale name) or the server's IP |
| `DEPLOY_USER` | secret | `deploy` (optional, this is the default) |
| `DEPLOY_SSH_KEY` | secret | Private key `~/.ssh/stonks_deploy` |
| `DEPLOY_KNOWN_HOSTS` | secret | Output of `ssh-keyscan stonks` run from a tailnet machine |
| `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` | secret | Tailscale OAuth client with tag `tag:ci` (skip in public mode) |
| `STONKS_URL` | variable | `https://stonks.<tailnet>.ts.net` or your domain (optional; enables the post-deploy version check) |

Without `DEPLOY_HOST` there is no server to deploy to. The Deploy workflow's `gate` job then ends with a notice after each release and the `deploy` job is skipped, so the release stays green. A manual "Run workflow" without it fails and names the missing secret. A local PC install sets none of these.

Also create an environment named `production` (Settings > Environments). Add yourself as a required reviewer if every deploy should wait for a click.

Turn on **secret scanning** and **push protection** (Settings > Code security). They cannot be set from a file.

### Rotation

| Secret | When | How |
|--------|------|-----|
| `STONKS_CLI_TOKEN`, `STONKS_SCHEDULER_TOKEN` | Every 90 days, and before they expire | Make a new personal API token in the console, put it in `.env`, `docker compose up -d`, revoke the old one |
| `STONKS_API_TOKEN` (old shared token) | Remove it before the next release | Set the two tokens above, then empty it. The next release refuses it ([security.md](security.md#the-old-shared-token)) |
| Broker and data keys | Every 90 days or per the vendor | Vendor console, then `.env` |
| `DEPLOY_SSH_KEY` | Yearly | New key pair, update `~deploy/.ssh/authorized_keys` and the secret |
| B2/R2 keys | Yearly | New app key scoped to the bucket, then `backup.env`. Keep `RESTIC_PASSWORD` (it encrypts the old snapshots) |
| Tailscale OAuth client | Yearly | New client, update both secrets |

Optional: keep an encrypted copy of `.env` and `backup.env` in the repo with [sops](https://github.com/getsops/sops) and an age key that only you hold.

## 3. First deploy

```mermaid
sequenceDiagram
  participant You
  participant GH as GitHub Actions
  participant VM as Server
  You->>GH: git tag v1.0.0 && git push --tags
  GH->>GH: Release: build amd64+arm64 image, SBOM, provenance
  GH->>GH: GitHub release with the CHANGELOG section
  GH->>VM: Deploy: rsync deploy/, docker login (job token)
  GH->>VM: deploy.sh v1.0.0
  VM->>VM: pull, stop, snapshot, backup, db init, start
  VM-->>GH: healthy (or rolled back)
```

1. Bump `version` in `pyproject.toml`, write its section in `CHANGELOG.md` (`git cliff --unreleased` lists the commits), commit.
2. `git tag v1.0.0 && git push origin v1.0.0`.
3. Watch **Release**, then **Deploy**, in the Actions tab. Without the `DEPLOY_HOST` secret, Deploy is skipped (see [above](#in-github-settings--secrets-and-variables--actions)).
4. On the server, run `docker compose run --rm api stonks users bootstrap --email you@example.com` once. Then open `https://stonks.<tailnet>.ts.net`, sign in and set up the second factor. Every call needs a sign-in or a token. Behind Caddy the API trusts forwarded client IPs only from the Compose network (`STONKS_DOCKER_SUBNET`).

The release fails on purpose if the tag does not match `pyproject.toml`, or if the tagged commit is not on `main`.

## 4. Updates

Every release deploys itself. What `deploy.sh` does, in order:

```mermaid
flowchart TD
  P[Pull the images] --> V{Stonks image's<br/>provenance verifies?}
  P -- fails --> X[Refuse, nothing stopped,<br/>alert]
  V -- no --> X
  V -- yes --> Dr{App drained?}
  Dr -- "no: tickets, trading run, engine" --> X2[Refused, nothing stopped]
  Dr -- yes --> St[Stop api, scheduler, lab-worker]
  St --> Sn[Local snapshot of /data]
  Sn --> Bk[Off-server restic backup]
  Bk --> M[stonks db init<br/>migrations]
  M --> Up[Start new tag]
  Up --> H{Healthy within 3 min?}
  H -- yes --> Done[Record tag, prune old snapshots,<br/>install crontab, alert 'deployed']
  H -- no --> R[Restore snapshot, start previous tag,<br/>alert 'rolled back']
  M -- fails --> R
  Sn -- fails --> R2[Data untouched, start previous tag,<br/>alert 'rolled back']
  R0{Room for a snapshot<br/>and to put it back?} -- yes --> P
  R0 -- no --> X
```

- First `deploy.sh` pulls the images, then checks the build provenance of the Stonks image it pulled last with `gh attestation verify` against the digest the registry gave. An image that no GitHub workflow of the expected owner built never runs, and nothing is stopped. The owner is the `<owner>` of `ghcr.io/<owner>/...`, or `STONKS_PROVENANCE_OWNER` in `deploy/.env`. The server needs the GitHub CLI (`gh`). The Deploy workflow hands it a read-only job token. On the server by hand, set `GH_TOKEN` if `gh` asks to sign in. `STONKS_VERIFY_PROVENANCE=false` skips the check with a warning, for an image you built yourself. `rollback.sh` checks the older image the same way.
- **Trading comes first** (REQ-OPS-DEP-17). Before anything stops, `deploy.sh` asks the running app to drain, with the admin token in `STONKS_CLI_TOKEN`. The app refuses while approved tickets are in or near their submit window, a trading run is due or the intraday engine runs. The script then ends with exit code 4 and the old version keeps running. Lab runs stop after their current trial and continue after the update. `rollback.sh` asks the same.
- When it cannot wait, or the app hangs: `deploy.sh v1.2.3 --override "why it cannot wait"`, or the field **override_reason** of the Deploy workflow. The reason goes to the audit log (`app.drain_override`) when the app answers, and always to `deploy-overrides.log` next to the data folder. A version from before the drain cannot say whether trading runs, so the first upgrade from it needs the override too.
- **The data is safe before it changes** (REQ-OPS-DEP-4, REQ-OPS-DEP-5). Before anything stops, the script checks that twice the size of the data (without the app's backups) is free: once for the snapshot and once to unpack it again. A snapshot gets its name only when it is complete and reads back. When it is not, the data was never touched and the old version starts again. A restore unpacks next to the live files first, makes the unpacked state safe to start on like every other restore, then swaps them, and moves what it replaced to `pre-restore-<time>` in the data folder. Delete that folder once you do not need it. When the server stops in the middle of a restore, the next `deploy.sh`, `rollback.sh` or `restore.sh` finishes or undoes it first and an alert says which. The nightly backup only sends an error, copies nothing and starts nothing, since a person has to choose the version. When the data folder cannot be made whole, the scripts start nothing ([runbooks/deploy-failed.md](runbooks/deploy-failed.md#5-a-restore-was-cut-short)).
- Downtime is the length of the snapshot plus migrations, usually under a minute. Deploy outside the daily loop (22:30 to 23:00 UTC).
- Tags with a suffix (`v1.3.0-rc.1`) are published as pre-releases and are not deployed automatically. Deploy them with **Actions > Deploy > Run workflow**.
- Dependabot opens grouped update PRs every Monday (Python, npm, Docker, Compose, Actions, Terraform). CI must pass before merge.
- The OS patches itself (`unattended-upgrades`) and reboots at 04:30 UTC when needed. The containers restart on their own.
- The monthly patch window (the 8th, 05:00 UTC, `deploy/crontab`) refreshes the Caddy and restic images and removes images unused for 90 days. It never starts or changes the api.

## 5. Roll back

Automatic: a failed deploy rolls itself back (section 4).

By hand, from GitHub: **Actions > Deploy > Run workflow** with the older tag. It runs the full deploy (snapshot, migrations are no-ops for older code, health check).

By hand, on the server:

```bash
/opt/stonks/deploy/scripts/rollback.sh               # previous tag, data as is
/opt/stonks/deploy/scripts/rollback.sh --with-data   # also restore the pre-deploy snapshot
/opt/stonks/deploy/scripts/rollback.sh v1.2.0        # a specific tag
```

Use `--with-data` only if the newer version's migrations broke the older one. The app goes on without every tick, order and ingest since that deploy. That newer data stays in `pre-restore-<time>` in the data folder. Everybody signs in again, and portfolios at a broker stay halted until a reconcile passes ([operations.md](operations.md#what-a-restore-does-to-the-restored-data)). The version you go back to does this on the unpacked copy before it becomes the live data, so a tag from before this step is refused and nothing stops. See [runbooks/deploy-failed.md](runbooks/deploy-failed.md).

## 6. Backups

| What | Where | When | Keeps |
|------|-------|------|-------|
| Pre-deploy snapshot | `/srv/stonks/snapshots/pre-<tag>-<time>.tar.gz` | Every deploy | Last 5 |
| Off-server backup (restic, encrypted) | B2 or R2 bucket | 02:30 UTC nightly, and every deploy | 7 daily, 4 weekly, 12 monthly |
| Restore test | Scratch volume, wiped after | 1st of the month, 04:00 UTC | Result in healthchecks.io. Fails if the state DB is missing or lost rows |

`backup.sh` asks the running api to take the backup (`python -m stonks.ops backup --server http://127.0.0.1:8000` inside the api container, with the admin token in `STONKS_CLI_TOKEN`, or the old `STONKS_API_TOKEN` until the next release). The api holds the lake, so it copies it in one DuckDB transaction, and the state DB through SQLite's online backup, into `/data/backups`. restic uploads that folder. Nothing stops. If the api cannot take the backup, the run fails (healthcheck `/fail` and a notice) and the writers keep running. Only an older image without the online backup, or `--services-stopped`, copies the whole volume with the writers (api, scheduler and lab-worker) stopped. It starts them again only if they ran before.

The backup secrets reach the restic container only. Compose gives `backup.env` to the `restic` service alone, and the app containers read `.env`. A compromised app cannot read or delete the off-server copies.

Set up the bucket, then put its values in `backup.env`:

- **Backblaze B2**: create a private bucket and an application key limited to it. `RESTIC_REPOSITORY=s3:https://s3.<region>.backblazeb2.com/<bucket>/stonks`.
- **Cloudflare R2**: create a bucket and an R2 API token with object read/write on it. `RESTIC_REPOSITORY=s3:https://<account-id>.r2.cloudflarestorage.com/<bucket>/stonks` and `AWS_DEFAULT_REGION=auto`.

Store `RESTIC_PASSWORD` in your password manager too. Without it the backups cannot be read.

Useful commands (in `/opt/stonks/deploy`):

```bash
./backup/backup.sh                                             # back up now
docker compose --profile backup run --rm restic snapshots      # list backups
./backup/restore-test.sh                                       # prove a restore works
```

## 7. Restore

After losing the server: create a new one (section 1), set `.env` and `backup.env` (same `RESTIC_*` values), deploy the same tag, then:

```bash
/opt/stonks/deploy/backup/restore.sh            # latest; or pass a snapshot id
```

It asks you to type `RESTORE` and keeps a local copy of the current data. Then `python -m stonks.ops restore-snapshot` brings back the state DB, the artifacts and the lake together. It moves the files already in `/data` aside as `<name>.pre-restore-<time>`, never deletes them, and checks that the users, strategies and orders row counts match the snapshot. A snapshot without the state DB or the lake, or from a newer version, is refused and nothing changes. If the server stops in the middle, run the script again: it puts the old data back first and starts over. Then it restarts and checks health.

The monthly restore test runs the same restore into a scratch folder and then `python -m stonks.ops check-restore`. It fails when the state DB is missing, empty or has fewer rows than the snapshot.

## 8. Monitoring

```mermaid
flowchart LR
  U[Uptime check<br/>every 1-5 min] -->|GET /api/health| C[Caddy]
  J[cron: backup, restore test,<br/>host check] -->|ping / fail| HC[healthchecks.io]
  SCH[scheduler: ingest, tick, health] -.->|ping / fail| HC
  HC -->|missed or failed| W[Webhook / email]
  J -->|problem| W
  API[stonks alerts] -->|STONKS_NOTIFY_WEBHOOK_URL| W
```

1. **Dead-man checks.** In [healthchecks.io](https://healthchecks.io) (free for 20 checks) or a self-hosted Uptime Kuma, create one check per job and put its ping URL in `backup.env` (`HC_PING_HOST`, `HC_PING_BACKUP`, `HC_PING_RESTORE_TEST`) or `.env` (the others):

   | Variable | Schedule | Grace |
   |----------|----------|-------|
   | `HC_PING_HOST` | every 5 minutes | 15 minutes |
   | `HC_PING_SCHEDULER` | every 5 minutes | 15 minutes |
   | `HC_PING_BACKUP` | daily 02:30 UTC | 2 hours |
   | `HC_PING_RESTORE_TEST` | monthly, 1st, 04:00 UTC | 1 day |
   | `HC_PING_INGEST`, `HC_PING_TICK`, `HC_PING_HEALTH` | weekdays after the close | 1 hour |

   The three in `backup.env` are pinged by the scripts in `deploy/`. `HC_PING_SCHEDULER` is pinged by the scheduler itself while it lives ([Outside check](#outside-check)). The last three are pinged by the default `ingest_prices`, `tick` and `health` jobs through their `ping_url_env`. Leave one empty to turn it off. Connect healthchecks.io to the same chat channel as `STONKS_NOTIFY_WEBHOOK_URL`.

2. **Uptime check.** Public mode: point an external monitor (healthchecks.io does not do this; use UptimeRobot, Better Stack or Uptime Kuma) at `https://<domain>/api/health`. Tailscale mode: nothing outside can reach the server, so `HC_PING_HOST` doubles as the uptime signal. If the server dies, the pings stop and you get an alert.

3. **Host limits.** `check-host.sh` alerts when disk passes 80 %, memory 90 %, or the 15-minute load 90 % of the cores, and when a container is down or the API unhealthy. Change the limits with `ALERT_*_PCT` in `.env`. Repeated alerts are sent at most once an hour.

4. **Logs.** Docker keeps 10 x 50 MB of JSON logs per container (REQ-OPS-OBS-7). Read them with `docker compose logs -f api scheduler`. Stonks logs are structlog JSON, so `| jq` works.

### Outside check

Every install needs one, the home PC too. A machine that is off, asleep or crashed cannot send an alert itself, so a service outside must notice that it went silent (REQ-OPS-HLT-10).

```mermaid
flowchart LR
  S["Stonks scheduler"] -->|"every 5 minutes"| H["healthchecks.io"]
  H -->|"20 minutes of silence"| Y["You: email, Telegram, phone"]
```

1. Make a free account at [healthchecks.io](https://healthchecks.io), or use an Uptime Kuma on **another** machine. One on the same machine goes silent with it.
2. Add a check: period 5 minutes, grace 15 minutes. Under Integrations add an address you read during the day.
3. Put its ping URL in the env file the app reads (`.env` at the repo root on a local PC, `deploy/.env` with Compose): `HC_PING_SCHEDULER=https://hc-ping.com/...`. Keep the URL private, anyone who has it can fake a healthy Stonks.
4. Restart the app (Operations, Deploys, Restart). Within a minute or two the check at healthchecks.io turns green, and the Health page shows **Outside check** as fine.
5. Try it once: stop the app for 25 minutes when no trading run is due and see that the message arrives.

The restarts of an update take a few minutes and stay inside the grace time. While no URL is set, the Health page shows a warning.

## 9. Size and cost

| Item | Choice | About per month |
|------|--------|-----------------|
| VM | 2 vCPU, 4 GB RAM, 40 GB disk (Hetzner CX22 class) | 4 to 6 EUR |
| Block volume | 20 GB | 1 EUR |
| Object storage | B2 (first 10 GB free, then about 6 USD/TB) or R2 (10 GB free) | 0 to 1 EUR |
| Tailscale | Personal or Starter plan | 0 to 6 USD per user |
| healthchecks.io | Free plan | 0 |
| **Total** | | **about 6 to 10 EUR** plus Tailscale seats |

Prices change; check the provider pages. DigitalOcean's 2 vCPU / 4 GB droplet costs about 24 USD.

Sizing:

Measured sizes for 1, 5 and 20 traders, and how they were measured, are in [capacity.md](capacity.md). In short:

- **RAM.** The API idles at a few hundred MB. Each lab or backtest job adds more (`[api].max_concurrent_jobs`, default 2). 4 GB is enough for a few traders. Move to 8 GB if the monitor reports memory alerts during jobs.
- **Disk.** Daily bars cost about 12 KB per ticker-year in Parquet and 23 KB in the DuckDB table. Intraday bars grow much faster. Keep the volume under 70 % full, since snapshots need room too. A deploy needs twice the size of the data free. Grow it with `volume_size_gb` (or in the provider console), then `sudo resize2fs /dev/disk/by-label/stonks-data`.
- **CPU.** Run heavy lab work on the lab worker (next section) so it never slows the console.

## 10. Lab offload

Tuning, survival suites, sweeps and MCPT can keep every core busy for minutes. Inside the API they also compete with traders' requests. The lab worker runs them in their own container with their own limits.

```mermaid
flowchart LR
  T[Trader] -->|POST /api/lab/runs| A[api]
  A -->|1. publish if stale| SN[("lab_snapshots/<br/>read-only lake copy")]
  A -->|2. jobs row, executor=worker| Q[("state.sqlite<br/>jobs queue")]
  W[lab-worker] -->|3. claim| Q
  W -->|4. read| SN
  W -->|5. result, heartbeat| Q
  A -->|6. result, events| T
```

1. The API gets a lab run, sweep or Studio lab run. When `STONKS_LAB_EXECUTOR=worker`, it does not run it. It writes the job row with `executor = worker`.
2. First it makes sure a fresh read-only copy of the lake exists under `/data/lab_snapshots`. It builds a new one when an ingest or bar fetch finished since, a universe, its members or an index history changed, or the copy is older than an hour. With Parquet bars the copy is small: the bar files are hard links.
3. The worker claims the oldest queued job, opens the copy read-only and runs the same handler the API would. DuckDB allows one writer, and the worker never writes the lake.
4. Progress, the result and registered strategies go to the real state DB and artifacts. The job row, its event stream and its result route work as before.
5. Cancel works: the worker checks a flag at every heartbeat and stops at the next checkpoint. A worker that dies stops its heartbeat, and its job fails after two minutes. A worker you stop (SIGTERM, `docker compose restart`) puts its running job back in the queue, and a restart with the same `--id` reuses its row.

Turn it on:

```bash
# deploy/.env
COMPOSE_PROFILES=scheduler,lab-worker
STONKS_LAB_EXECUTOR=worker
STONKS_LAB_WORKER_CPUS=2      # CPU limit, also the most processes in its pool
STONKS_LAB_WORKER_MEMORY=3g   # memory limit: 1 GB plus 2 GB for each process
docker compose up -d
```

- The worker gets a quarter of the API's CPU weight, so the API wins when both are busy.
- A lab run that must fetch missing data first (`ensure_data`) stays in the API, because the fetch writes the lake. Run `stonks universe ensure` first to offload it.
- Run more workers to run more jobs at once: `docker compose up -d --scale lab-worker=2`. Each runs one job at a time.
- For a big search, resize the VM for an hour (Hetzner and DigitalOcean resize in about a minute), raise `STONKS_LAB_WORKER_CPUS` and `STONKS_LAB_WORKER_MEMORY`, and resize back.
- Watch it: `docker compose exec lab-worker python -m stonks.lab.offload status`, the `lab_queue` health check and the `stonks_lab_*` metrics ([operations.md](operations.md#lab-worker)).

The `lab-worker` service shares the data folder with the API on a local disk: its queue is the SQLite state DB, and SQLite on a network file system is not safe. A worker on another machine uses the API instead.

### A worker on another machine

A big PC at home can run the lab jobs of a cloud server. It reaches the API over Tailscale (or public HTTPS) and never opens the server's state DB or lake.

```mermaid
sequenceDiagram
  participant W as PC: lab worker
  participant A as api (server)
  W->>A: POST /api/lab/worker/claim
  A-->>W: job, snapshot name, trial ledger
  W->>A: GET /api/lab/worker/snapshots/{name} (once per snapshot)
  loop every heartbeat_seconds
    W->>A: POST .../jobs/{id}/heartbeat (progress)
    A-->>W: cancel requested?
  end
  W->>A: POST .../jobs/{id}/complete (result, ledger rows, registered strategies)
```

1. On the server, set `STONKS_LAB_EXECUTOR=worker` in `deploy/.env` and restart the api. The `lab-worker` profile is optional: both kinds of worker share one queue.
2. Sign in as an admin, open Profile, and create an API token with the **Lab worker** scope only (it asks for a code). That token reaches the worker routes and nothing else.
3. On the PC, install Stonks (`uv sync`) and run:

```bash
export STONKS_LAB_WORKER_TOKEN=stk_...
uv run python -m stonks.lab.offload worker --api https://stonks.your-tailnet.ts.net
```

- It downloads the current lake snapshot into `<data dir>/lab_worker/lab_snapshots` (or `--work-dir`) and keeps it until the server publishes a newer one. With Parquet bars the first download is the whole bar history, later ones only when the lake changed.
- Each job runs on scratch stores under `<work dir>/jobs/<job id>`, seeded with the trial ledger (so trial counts and the deflated Sharpe see every earlier trial, P2) and the active strategies (for the pool correlation test). They are deleted after the upload.
- The result comes back with the ledger rows, trial matrices and any registered strategy (always `shadow`). The job row, its events and its result route work as for any job.
- The server checks an upload before it keeps any of it. Every strategy must be in the server's own catalog, and the run and the strategy belong to the person who queued the job, whatever the worker sends. An upload that does not pass fails the job at once with a plain message, so run the same Stonks version on both machines.
- Only the machine that trained a model file loads it. A strategy that saves one (`learning_ranker`, `trendline_meta_label`) goes to a worker on the server while one is up. With none up the remote worker runs it, the result and the ledger rows come back, and the strategy does not go on trial. The job says so.
- Cancel works through the heartbeat. Ctrl+C or SIGTERM hands the running job back to the queue. A PC that goes to sleep stops its heartbeat, and its job fails after `lease_seconds`.
- The token goes only over https, to a loopback URL, or to a host listed in `STONKS_API_TRUSTED_HOSTS` (for plain http inside a trusted network).
- A remote worker takes lab runs and sweeps. Jobs that read server files stay for a worker on the server: Studio lab runs (drafts and user code) and lab runs of a registered strategy (its artifact). Run the `lab-worker` service too if you queue those, or take `studio_lab_run` out of `[lab.offload] kinds`.
- Run the same Stonks version on both sides, so the rows it uploads have the same columns.

## Local home server guide

The same stack on a machine at home. Traders reach it over Tailscale. Your router opens no port.

```mermaid
flowchart LR
  P[Phone or laptop<br/>Stonks PWA] --> TS[Tailscale tailnet<br/>WireGuard]
  subgraph home["Home server (Docker)"]
    C[Caddy :443] --> A[api]
    S[scheduler] --> A
    A --> G[ib-gateway<br/>ibkr network]
    A --> M[model-server<br/>optional]
    V[("/data")]
    A --- V
  end
  TS --> C
  G --> IB[(IBKR servers)]
  V -. restic, encrypted .-> B[(Cloud bucket or<br/>another machine)]
  UPS[UPS] -. NUT upsmon .-> home
```

### Hardware

- **A low-cost mini PC** is plenty: an Intel N100 class box with 16 GB RAM and an SSD (256 GB or more). It idles at a few watts.
- **Or your own PC**, if it stays on.
- **Memory.** The core needs about 1 GB. Add 1 GB per IB Gateway and 3 GB for a lab worker. 16 GB leaves room for all of them.
- **AI model server.** A 7 to 8B model at 4 bit needs about 6 GB more RAM and runs slowly on a mini PC's CPU. For a quick assistant use a PC with 32 GB RAM or an NVIDIA GPU with 8 GB of VRAM or more.
- **An SSD**, not an SD card or a USB stick. SQLite and DuckDB write often.

### Install Docker

- **Linux (Ubuntu or Debian, recommended).** Install Docker Engine and the Compose plugin from [docs.docker.com](https://docs.docker.com/engine/install/). Add your user to the `docker` group.
- **Windows.** Install Docker Desktop with the WSL 2 backend. Keep the repo and the data folder inside the WSL file system (for example `/home/you/stonks`), not on `C:`. SQLite over the Windows mount is slow and not safe.

### Clone and configure

```bash
git clone https://github.com/OWNER/stonks.git /opt/stonks
cd /opt/stonks/deploy
cp .env.example .env && chmod 600 .env
cp backup.env.example backup.env && chmod 600 backup.env
sudo mkdir -p /srv/stonks/data        # or set STONKS_DATA_PATH to your folder
sudo chown 10001:10001 /srv/stonks/data
```

Fill in `.env` and `backup.env` as in [2. Set the secrets](#2-set-the-secrets). On a home server:

- `STONKS_IMAGE` and `STONKS_IMAGE_TAG`: the published image and a release tag.
- `STONKS_DATA_PATH`: a folder on the SSD.
- `COMPOSE_FILE=compose.yaml:compose.tailscale.yaml` and `STONKS_DOMAIN=<machine>.<tailnet>.ts.net`.

Then start it and create the first user:

```bash
docker compose up -d
docker compose run --rm api stonks users bootstrap --email you@example.com
```

To update, run `./scripts/deploy.sh <tag>`. It takes the same snapshot, runs the migrations and checks health, as on the cloud. Install `deploy/crontab` for the nightly backup, the restore test and the host check.

### Phone access with Tailscale

1. Install Tailscale on the server (`curl -fsSL https://tailscale.com/install.sh | sh`, then `sudo tailscale up`).
2. In the Tailscale admin console turn on **MagicDNS** and **HTTPS certificates** ([deploy/tailscale/README.md](../deploy/tailscale/README.md)).
3. Keep `compose.tailscale.yaml` in `COMPOSE_FILE`. Caddy then gets a real `*.ts.net` certificate from Tailscale.
4. Set `STONKS_BIND_IP` to the output of `tailscale ip -4`, so Caddy listens on the tailnet only and not on your home network. Without it Caddy binds `0.0.0.0`.
5. Install Tailscale on each phone, open `https://<machine>.<tailnet>.ts.net` and add the console to the home screen. The PWA and web push work over the tailnet.

`tailscale serve` can also put Tailscale's own HTTPS in front of Caddy. The overlay above is simpler and matches the cloud setup.

### Start on boot

- Every service has `restart: unless-stopped`, so the containers come back when Docker starts.
- **Linux:** `sudo systemctl enable docker containerd`.
- **BIOS:** set "Restore on AC power loss" to **Power on**. The machine then boots by itself after a power cut.
- **Windows:** in Docker Desktop turn on "Start Docker Desktop when you sign in", and let Windows sign in automatically. Docker Desktop runs only after a sign-in. A Linux box avoids this.

### Sleep off

Turn off sleep, hibernate and disk spin-down. A sleeping server misses the tick, and the gateway loses its session.

- Linux: `sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target`
- Windows: in Power options set sleep to "Never", then run `powercfg /hibernate off`.

### UPS and power loss

- A small UPS (600 VA or more) rides through short cuts and gives time for a clean shutdown on long ones.
- Connect it by USB and run NUT (`sudo apt install nut`). Set `upsmon` to shut the machine down at low battery. The shutdown stops Docker, which stops each container within its grace period.
- SQLite (WAL mode) and DuckDB survive a clean stop. A hard power cut is usually fine too, but a torn write is possible. That is what the backups are for.

When the power comes back:

- The machine boots (the BIOS setting), Docker starts and the containers restart.
- The **scheduler** catches up the latest missed run of each job (tick, ingest, health) within 72 hours and skips older ones.
- The **IB Gateway** logs in again by itself. It needs your IBKR Mobile approval only if the weekly session expired in the meantime.
- **Auto orders are never sent late.** Tickets expire at the submit deadline, and the next tick decides again from fresh data.

### Backups off the machine

A backup on the same disk is not a backup. A dead SSD, a theft or a fire takes both copies.

- Without Docker (the local PC install), turn on `[backup.offsite]`: see [operations.md](operations.md#backups-off-the-machine).

- Use the `backup` profile (restic, encrypted) with a cloud bucket, as in [6. Backups](#6-backups). B2 or R2 cost cents a month at this size.
- Or back up to another machine, for example `RESTIC_REPOSITORY=sftp:user@nas:/backups/stonks` or a restic REST server.
- Test a restore now and then: `./backup/restore-test.sh`. The crontab runs it monthly.
- Keep `RESTIC_PASSWORD` in your password manager, not only on the server.

### Home network

- Open **no ports** on your router. No port forwarding, no UPnP.
- Tailscale connects out only, so it works behind any home router.
- The gateway also connects out to IBKR only.

## IB Gateway

Live and broker paper trading at Interactive Brokers go through IB Gateway containers. The full guide is [deploy/ibkr/README.md](../deploy/ibkr/README.md). It covers the secret files, the dedicated username, the weekly 2FA on IBKR Mobile, the daily restart and a one-off VNC login.

```bash
# after creating deploy/ibkr/secrets/paper_username.txt and paper_password.txt
docker compose --profile ibkr-paper up -d
# later, after creating live_username.txt and live_password.txt
docker compose --profile ibkr-live up -d
```

- The gateways sit on the internal `ibkr` network. Only `api` and `scheduler` can reach them. Nothing is published on the host.
- The credentials come from Docker secret files that only the gateway reads.
- **Never run the paper and live gateways with the same username.** Each login kicks the other off.
- Each gateway needs about 1 GB of memory.

## AI model server

The optional `ai` profile runs an [Ollama](https://ollama.com) model server for the AI assistant (roadmap 20.4). It listens on the default network only, with no port on the host. Stonks talks to it natively (`/api/chat`), so use the base URL without `/v1`.

```bash
# in deploy/.env
COMPOSE_PROFILES=scheduler,ai
STONKS_AI_BASE_URL=http://model-server:11434
```

```bash
docker compose up -d
docker compose exec model-server ollama pull <model>
```

- Models live in the `models` volume, several GB each.
- `STONKS_AI_MEMORY` sets the memory limit (default 8 GB).
- With an NVIDIA GPU and the NVIDIA container toolkit, add `gpus: all` to the service. On the owner's PC `compose.pc.yaml` does it, and publishes the server on `127.0.0.1:11434`. Stop native Ollama first: never run both with a model loaded.
- The image is pinned by tag and digest to the version the PC runs natively (0.40.21). Update both on purpose.
- The chat needs a 32k context. `qwen3.5:9b-q4_K_M` fits that in about 8 GB of VRAM; the status line warns when part of the model runs on the CPU.
- Ollama 0.32.1 or newer parses tool calls of Qwen3.5 and Gemma 4 well. Stonks reads the version at startup and logs a warning below that, and the status page warns too.
- Any other OpenAI-compatible endpoint (Strata, vLLM, a llama.cpp server) works too. Point `STONKS_AI_BASE_URL` at it, ending in `/v1`.
- [Strata](operations.md#strata) runs mixture of experts models such as Qwen4 35B-A3B on a 10 GB card, natively on Windows. It has no Compose service here: run it on the host on `127.0.0.1:8091`, with a hidden scheduled task "Strata server" like the Ollama one. It needs about 13 GB of RAM beside the card, so check the WSL memory limit first. Keep Ollama as the fallback.
- A host outside your LAN must be accepted by an admin before any chat text goes to it.
- Chat attachments live under `data/assistant/attachments` next to the state file. Back up the `data` volume as usual.
- The chat needs five Ollama settings. The `model-server` service sets them, and its healthcheck fails when one is missing:

  | Setting | Why |
  |---|---|
  | `OLLAMA_FLASH_ATTENTION=1` | Faster answers and a smaller context in memory |
  | `OLLAMA_KV_CACHE_TYPE=q8_0` | Halves the context's memory, so 32k fits a 10 GB GPU |
  | `OLLAMA_NUM_PARALLEL=1` | One request at a time. Stonks queues the rest |
  | `OLLAMA_MAX_LOADED_MODELS=1` | Only one model sits on the GPU. Stonks switches models itself ([operations.md](operations.md#model-switching)) |
  | `OLLAMA_CONTEXT_LENGTH=32768` | The window of requests that name none, such as briefings and research. Ollama's own default is 4k on a card under 24 GB. Keep it the same as `[assistant] num_ctx` |

  A native Ollama (the Windows `Ollama server` task) needs the same five as user environment variables. Stonks cannot read them over the API, so check them by hand after an Ollama update. What Stonks does check: the status page warns when the model runs below 100% on the GPU, and health warns when two models are loaded.

### Restarting Ollama on a Windows PC

Stopping the scheduled task leaves `ollama.exe serve` running, so a restart can keep the old server. Restart it like this:

```powershell
Stop-ScheduledTask -TaskName 'Ollama server'
Get-Process ollama, llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
Start-ScheduledTask -TaskName 'Ollama server'
```

Then confirm the GPU. The server log must have an `inference compute` line that names the card, for example `CUDA0 NVIDIA GeForce RTX 3080`. `ollama ps` must show `100% GPU` for the loaded model. If it shows `100% CPU`, the server started while memory was short: free memory and restart it once more.

## Public mode (no Tailscale)

1. Point a DNS `A` (and `AAAA`) record at the server.
2. Terraform: `public_https = true` and `ssh_allowed_cidrs = ["<your ip>/32"]`, no Tailscale key.
3. `.env`: delete the `COMPOSE_FILE` line, set `STONKS_DOMAIN=stonks.example.com`.
4. GitHub: `DEPLOY_HOST` is the public IP; leave the Tailscale secrets empty. Allowing GitHub-hosted runners to SSH in means opening port 22 widely; prefer Tailscale or a self-hosted runner.

Caddy then gets a Let's Encrypt certificate by itself. Everyone on the internet can reach the login surface, so leave the old `STONKS_API_TOKEN` empty and use personal API tokens.

## Home PC with Compose

The owner's Windows PC runs the same image as the cloud, in Docker Compose inside a dedicated WSL distro named `stonks` (Ubuntu 24.04 with systemd and docker-ce, no Docker Desktop). The owner chose this on 2026-12-07 (CTR1). It replaces the native app and its WinSW service. Until the cutover, the native app in [Local PC without Docker](#local-pc-without-docker) keeps running. At the cutover, stop and disable the service (or the `Stonks app` task, whichever runs the app) instead of the task alone.

```mermaid
flowchart LR
  subgraph win["Windows 11 (native)"]
    TS["Tailscale serve<br/>https://pc.tailnet.ts.net"]
    G[Gatus status page]
    M[stonks-monitor]
    D[Auto deployer]
  end
  subgraph wsl["WSL distro 'stonks'"]
    A["api 127.0.0.1:8001<br/>scheduler in process"]
    W[lab-worker, optional]
    O[model-server, GPU<br/>profile ai]
    B[monitor-bridge :8097]
    P[socket-proxy<br/>internal network]
    V[("/srv/stonks/data<br/>ext4")]
    R[restic timer]
  end
  TS --> A
  G --> A
  M --> B --> P
  D --> A
  A --- V
  W --- V
  R --> V
  R --> E[(E: restic repository)]
```

### Why a distro and not a Windows folder

- **Speed.** A Windows folder mounted into Linux goes through the 9p bridge. Listing, reading and checking small files is 100 to 1000 times slower than ext4 inside the distro (measured with a scratch benchmark of 20,000 files).
- **Safety.** SQLite and DuckDB file locks are not safe over that bridge.
- So the data lives at `/srv/stonks/data` inside the distro's own disk (a VHDX on `C:`), owned by uid 10001, the user the image runs as.

### What the PC overlay changes

`deploy/compose.pc.yaml` sits on top of `compose.yaml`. Set `COMPOSE_FILE=compose.yaml:compose.pc.yaml` in `deploy/.env` (see `deploy/pc/env.pc.example`).

| Setting | Value | Why |
|---|---|---|
| api port | `127.0.0.1:8001` | The port the native app used: Tailscale serve, Gatus and bookmarks need no change. |
| Scheduler | in the api (`STONKS_SCHEDULER_BACKEND=in_process`) | The `scheduler` service and Caddy get the profile `cloud` and never start here. Two schedulers would fire every job twice. |
| `TZ` | `Europe/Berlin` | Same local time as the native app. |
| `init: true` | api, migrate, lab-worker | Reaps child processes and passes signals on. |
| `hostname` | `stonks-api` | Owner rows in the state DB keep one stable host name. |
| `stop_grace_period` | 12 minutes | The drain waits up to 9 minutes for running work. Docker must not kill it first. |
| Memory and CPU | api 14 GB and 12 CPUs, lab worker 6 GB and 8 CPUs | Start values. The rehearsal measures the peak; set `STONKS_API_MEMORY` to it plus 25 %. |
| DuckDB | `STONKS_DUCKDB_MEMORY_LIMIT` (6 GB), temp files under `/data/tmp/duckdb` | DuckDB stays well under the container limit. |
| `TMPDIR` | `/data/tmp` | `/tmp` is in memory and counts against the limit. |
| Docker logs | api 50 MB x 10, no line older than 90 days | Docker cuts by size. `stonks-log-prune.timer` clears old lines daily. |
| model-server | `gpus: all`, `127.0.0.1:11434`, one model loaded | Only after native Ollama is stopped. |
| restic | repository at `/mnt/e/stonks-restic` | The second disk. Not off-site. |

### WSL settings

The owner approved this `%UserProfile%\.wslconfig` (copy `deploy/pc/wslconfig.example`). It applies to every distro and needs `wsl --shutdown`, which stops any other running distro too.

| Key | Value | Why |
|---|---|---|
| `[wsl2] memory` | `18GB` | Start value. Windows keeps the rest. |
| `[wsl2] swap` | `8GB` | Room for a short peak. |
| `[wsl2] networkingMode` | `mirrored` | `127.0.0.1` inside the distro is `127.0.0.1` on Windows. |
| `[general] instanceIdleTimeout` | `-1` | The distro never stops when idle. |
| `[experimental] hostAddressLoopback` | `true` | Containers reach native Ollama on the host. |
| `[experimental] autoMemoryReclaim` | `gradual` | Linux page cache goes back to Windows slowly. |
| `[wsl2] vmIdleTimeout` | `2147483647` | The VM stays up even when no distro runs. |

There is no `sparseVhd`. WSL 2.7.3 turns sparse disks off because they can corrupt data, and the lake lives on this disk.

The PC never sleeps (power plan "Never"), and Windows Update has active hours set, so it does not restart during the trading day. Use a UPS, connect it by USB and set `STONKS_EXPECT_POWER_BACKUP=true`: the Health page then warns when the system sees no UPS, or when the PC runs on it. Windows shows a USB UPS as a battery. A Windows restart stops the distro without a drain. Before a planned restart, stop the api first: `docker compose stop api` sends SIGTERM, and the app drains (finishes or parks running work) within the 12 minute grace. The backfill crash guard is the net when that is skipped.

There is no pre-logon start and no shutdown script: the stack starts after the owner signs in, as the native app does today. A hidden keep-alive task holds the distro up.

### Setup

### Engine setup

Done on the owner's PC on 2026-12-08. No step needed an admin prompt, and no window opened.

1. **`.wslconfig`.** The old file is kept as `%UserProfile%\.wslconfig.bak-20261208`. The new one is a copy of `deploy/pc/wslconfig.example`. Check that no distro is running first (`wsl -l --running`), then run `wsl --shutdown`.
2. **The distro.** Its disk lives in `%UserProfile%\WSL\stonks` on `C:`, never on `D:`:

   ```powershell
   wsl --install -d Ubuntu-24.04 --name stonks --location $env:USERPROFILE\WSL\stonks --no-launch
   ```

   `--no-launch` skips the first-run user prompt, so the default user is `root` (`[user] default=root` in `/etc/wsl.conf`). systemd is on (`[boot] systemd=true`).
3. **Inside the distro**, as root:
   - Install `docker-ce`, `docker-compose-plugin` and `containerd.io` from Docker's apt repository.
   - Install `nvidia-container-toolkit` from NVIDIA's apt repository, then run `nvidia-ctk runtime configure --runtime=docker`. Never install a Linux NVIDIA driver in WSL: the Windows driver serves the GPU.
   - Install `systemd-timesyncd` and `tzdata`, and set the time zone to `Europe/Berlin`.
   - Run `systemctl enable docker containerd systemd-timesyncd`.
4. **The keep-alive task.** The hidden task `Stonks WSL keep-alive` runs for the signed-in user (no admin, `RunLevel Limited`), at sign-in and every 5 minutes, with `IgnoreNew`:

   ```powershell
   $user = "$env:USERDOMAIN\$env:USERNAME"
   $action = New-ScheduledTaskAction -Execute 'conhost.exe' `
     -Argument '--headless wsl.exe -d stonks -u root --exec /bin/sleep infinity'
   $triggers = @(
     (New-ScheduledTaskTrigger -AtLogOn -User $user),
     (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)))
   $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
   $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
     -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
   Register-ScheduledTask -TaskName 'Stonks WSL keep-alive' -Action $action -Trigger $triggers `
     -Principal $principal -Settings $settings
   ```

   It starts the distro after sign-in, and systemd then starts Docker.
5. **Power.** The Balanced plan already had sleep and hibernate set to Never, on AC and on battery. Windows Update active hours were already 10:00 to 04:00, the longest window Windows allows. Neither needed a change.

Checks, all passed on 2026-12-08:

| Check | Result |
|---|---|
| `docker run --rm hello-world` | Docker 29.10.1, Compose v5.8.1 |
| `docker run --rm --gpus all ubuntu:24.04 nvidia-smi` | RTX 3080, driver 621.14, 10240 MiB |
| `timedatectl` | NTP synchronized, Europe/Berlin, under 0.1 s from Windows |
| 30 minutes with no WSL session at all (keep-alive off) | Distro stayed up the whole time: same boot id, Docker not restarted, a probe container up 31 minutes, VM memory fell from 2.9 GB to 1.7 GB (gradual reclaim works) |
| No window | `conhost --headless` and `wsl.exe` own no visible window |

To undo the engine (the owner approves first): `Unregister-ScheduledTask 'Stonks WSL keep-alive'`, then `wsl --unregister stonks`, then put the `.wslconfig` backup back.

### Setup

With the engine in place, inside the distro:

```bash
git clone https://github.com/OWNER/stonks.git /opt/stonks
cd /opt/stonks/deploy
cp .env.example .env && chmod 600 .env          # secrets, as in section 2
cat pc/env.pc.example >> .env                   # then edit the PC lines
cp backup.env.example backup.env && chmod 600 backup.env   # RESTIC_REPOSITORY=/repo
sudo mkdir -p /srv/stonks/data/tmp
sudo chown -R 10001:10001 /srv/stonks/data
docker compose run --rm migrate
docker compose up -d --wait api
sudo ./pc/install-timers.sh "$USER"             # nightly backup, monthly restore test
```

- Never point `STONKS_DATA_PATH` at `/mnt/c` or another Windows drive.
- The image comes from GHCR as `sha-<full sha>`, public, pinned to the sha the deployer verified.
- Moving the real data in is the cutover: [runbooks/pc-compose-cutover.md](runbooks/pc-compose-cutover.md). Going back: [runbooks/pc-compose-rollback.md](runbooks/pc-compose-rollback.md).

### Backups on the PC

- The app's nightly backup lands in `/srv/stonks/data/backups`, on the same ext4 disk, because it hard-links bar partitions.
- The systemd timer `stonks-backup.timer` runs `deploy/backup/backup.sh` at 02:30 UTC: the api takes its online backup, then restic copies it to the repository on `E:`. `stonks-restore-test.timer` runs `restore-test.sh` on the 1st of each month. Both catch up once after the distro was down (`Persistent=true`). Cron is not running in WSL by default, so these are timers.
- `E:` is a second disk in the same PC, not an off-site copy. The app's own `offsite_backup` job sends an encrypted copy to a bucket once `[backup.offsite]` is on ([operations.md](operations.md#backups-off-the-machine)); an off-site restic repository can come later.

| Do | Command (inside the distro, in `/opt/stonks/deploy`) |
|---|---|
| Timers | `systemctl list-timers 'stonks-*'` |
| Last backup log | `journalctl -u stonks-backup --since yesterday` |
| Run a backup now | `sudo systemctl start stonks-backup` |

### Monitoring the containers

The `monitoring` profile adds two small services. Turn it on only after the app reads its secrets from files (`*_FILE`), not env: anything that can inspect a container sees its env.

- **socket-proxy** serves the Docker API read only (no POST, no exec) on an internal network. No host port reaches it.
- **monitor-bridge** (`python -m stonks.ops.monitor_bridge`) is the only way in from Windows, on `127.0.0.1:8097`. It answers `/health`, `/containers` (state, health, image, and OOM kills, exits and starts counted since it started) and `/stats` (CPU, memory against the limit, network and disk IO). It never calls inspect, so no env leaves Docker. Set `MONITOR_BRIDGE_TOKEN_FILE` to require a token on everything but `/health`.
- The native `stonks-monitor` reads the bridge and feeds the status page and the console.
- **Dozzle** (profile `dozzle`, optional) shows raw container logs on `127.0.0.1:8095`. Share it to tailnet admins with `tailscale serve`, never Funnel. Its restart and shell actions stay off: a restart there would skip the drain.

## Local PC without Docker

One Windows PC, one person, no Docker and no cloud server. This is how the owner runs Stonks 1.0.0 until the move to [Home PC with Compose](#home-pc-with-compose): `stonks serve` from a checkout, started hidden by a scheduled task, on the full EODHD lake with the backfill running inside the app. Nothing is deployed from GitHub, so the Deploy workflow skips (no `DEPLOY_HOST`).

```mermaid
flowchart LR
  B[Browser on the PC] --> A["stonks serve<br/>127.0.0.1:8001"]
  T["Task Scheduler<br/>task 'Stonks app', hidden"] -->|starts at sign-in| A
  A -->|lake_write lane| L[("STONKS_DATA_DIR<br/>lake, bars, state")]
  A -->|in-app backfill| V[EODHD]
```

The examples use `C:\Git\Stonks` as the checkout. Use your own path.

On the home PC, run it as a Windows service: see [Run it as a Windows service](#run-it-as-a-windows-service). The scheduled task of section 3 stays as the fallback.

### 1. Install and update

```powershell
cd C:\Git\Stonks
git checkout v1.0.0        # or: git pull on main
uv sync
```

Put the secrets (`EODHD_API_KEY`, `STONKS_SECRET_KEYS` and the rest from `.env.example`) in `.env` at the repo root, with the `HC_PING_SCHEDULER` URL of an [outside check](#outside-check), so you hear when the PC is off. The CLI reads it at start. Never put them in the task or a script.

### 2. The start script

A small script sets the data folder and the backfill switches, then starts the app. Keep it under `data\`, which git ignores:

```powershell
# C:\Git\Stonks\data\run-app.ps1
Set-Location C:\Git\Stonks
$env:STONKS_DATA_DIR = 'C:/Git/Stonks/data/eodhd'   # the full lake: lake.duckdb, bars\, state.sqlite
$env:STONKS_EODHD_PLAN = 'all_in_one'
$env:STONKS_BACKFILL_IN_APP = 'true'
$env:STONKS_BACKFILL_AUTO_START = 'true'
$env:STONKS_SCHEDULER_BACKEND = 'in_process'   # run the scheduled jobs inside the app
$env:STONKS_LOG_FILE = 'C:\Git\Stonks\data\eodhd\app.log'   # the app writes and rotates it
uv run stonks db init
uv run stonks serve --host 127.0.0.1 --port 8001 *>> C:\Git\Stonks\data\eodhd\app.log.console
```

- `STONKS_DATA_DIR` moves the lake, the state database and the artifacts together.
- `STONKS_SCHEDULER_BACKEND = 'in_process'` makes `stonks serve` run the scheduler (trading run, health, backup and the other daily jobs). Without it nothing runs the jobs: the default `auto` expects a separate scheduler process, and the app logs `scheduler.none` at start.
- `STONKS_LOG_FILE` makes the app write its own log and rotate it by size: 10 files of 50 MB at most (`[logging] max_mb` and `files`, REQ-OPS-OBS-7). No line is kept longer than 90 days (`max_age_days`). Only what the app prints outside its log, such as a crash trace, lands in `app.log.console`.
- While the app runs the scheduler it keeps the PC awake from an hour before the open to two hours after the close of every exchange the scheduled jobs use (`[wake]`, REQ-OPS-DEP-20). It never stops the screen from turning off. The health report's `missed_fires` check warns when a scheduled run still started more than 30 minutes late.
- Port 8001 leaves 8000 free for a development server.
- The app is the lake's only writer. The backfill runs on its own thread and writes through the app's `lake_write` lane, so the console and the lab work while it runs. See [backfill.md](backfill.md#running-it-inside-the-app). Never run `stonks ingest backfill run` against the same folder while the app runs.
- `127.0.0.1` keeps it on this PC. For a phone, use Tailscale (`tailscale serve`), never a router port. See [6. Phone access with Tailscale](#6-phone-access-with-tailscale).

### 3. The hidden scheduled task

Register the task once from PowerShell. `conhost --headless` keeps the console window hidden:

```powershell
$action = New-ScheduledTaskAction -Execute 'conhost.exe' `
  -Argument '--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Git\Stonks\data\run-app.ps1'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'Stonks app' -Action $action -Trigger $trigger -Settings $settings
```

| Do | Command |
|----|---------|
| Start | `Start-ScheduledTask -TaskName 'Stonks app'` |
| Restart | Operations, Deploys, Restart. Or `uv run stonks ops restart --reason "..." --server http://127.0.0.1:8001` (see [Restart and stop](#restart-and-stop)) |
| Stop | `uv run stonks ops drain --reason "..." --server http://127.0.0.1:8001`, then `Stop-ScheduledTask` once it says `drained` |
| Is it up? | `curl http://127.0.0.1:8001/api/health` |
| Log | `C:\Git\Stonks\data\eodhd\app.log` |

Stopping the task while the app works cuts what runs: on 2026-12-06 a plain stop cut the backfill in the middle of unit `DU:2026-11-30`. Every stop goes through the drain (REQ-OPS-CD-55).

### Restart and stop

A restart loses nothing: the app prepares first, leaves by itself, and its launcher starts it again. New work waits, data jobs stop after the ticker in hand and continue with the tickers left, and lab runs are waited for.

| Want | Do |
|---|---|
| Restart | Operations, Deploys, **Restart**, with a reason. Or `uv run stonks ops restart --reason "..."` |
| Restart without waiting for lab runs | `uv run stonks ops restart --reason "..." --checkpoint-jobs`. A lab run stops after its current trial and continues with the trials left |
| Give running work more time | `--deadline 30` (minutes, 10 by default) |
| See what it waits for | The same card, or `uv run stonks ops status` |
| Call it off | **Cancel the restart**, or `uv run stonks ops cancel` |
| Stop the app by hand | `uv run stonks ops drain --reason "..."`, then stop it once it says `drained`. An app nobody stops goes back to work after 15 minutes |
| It must restart now | **Force the restart** in the console, with a reason and the words `FORCE RESTART`. Refused while a trading run or a submit window is open |

- Work that does not finish before the deadline puts the restart off. Nothing is killed, and admins are told what still ran.
- Force is in the console only, so no script can cut running work.
- The commands talk to the running app. They need an admin's personal token in `STONKS_CLI_TOKEN`, and `--server` when the settings do not name the app's address.

### Run it as a Windows service

The scheduled task needs you signed in, and it gives up after 3 failed restarts. The Windows service under [WinSW](https://github.com/winsw/winsw) has neither limit (REQ-OPS-DEP-26):

- It starts at boot. Nobody needs to sign in.
- It opens no window (Windows runs services in session 0).
- Each start runs `stonks db init`, so new migrations apply.
- Every crash restarts it, after 10 s, 30 s, then 60 s each time, with no limit. The count resets after an hour without a crash.
- When the app crashes 3 times within an hour, every admin gets "Stonks keeps crashing" on their own channels (`[crash_watch]` in the config).
- A stop goes through the app's drain: running work reaches a safe point first. Nothing is cut off, so a stop can take minutes.
- The wrapper's logs roll at 10 MB (8 kept) in the service folder's `logs\`. The app rotates its log at 50 MB and keeps 10 files. The service also rolls it at each start with the same names.

```mermaid
flowchart LR
  W["WinSW service 'StonksApp'<br/>at boot, session 0"] --> H[service-host.ps1]
  H -->|"current.json there"| R["deploy home bin\run-app.ps1<br/>the release the deployer marks current"]
  H -->|"otherwise"| F["data\run-app.ps1<br/>this checkout"]
  R --> A["stonks serve<br/>127.0.0.1:8001"]
  F --> A
  S["Stop-Service"] --> D["stop-app.ps1<br/>drain, then exit"] --> A
```

**Which release runs.** When the auto deployer is set up ([design/auto-deploy.md](design/auto-deploy.md)), the service runs its launcher, `%LOCALAPPDATA%\StonksDeploy\bin\run-app.ps1`, which starts the release `current.json` names and starts it again after each deploy. Without it, the service runs the start script of section 2.

**Tell the deployer.** Set `runner = "service"` in the deployer's `deploy.toml` (`service_name = "StonksApp"` by default). The deployer then starts the app through the service, and an admin's Force ends the service's process, which Windows starts again. The account the deployer runs as needs the right to start the service and end its process, so install the service to run as that same account. The default, `runner = "task"`, keeps the scheduled task (REQ-OPS-CD-41).

**Install it once.** This is the one step that needs an admin prompt. Open PowerShell as administrator, signed in as the Windows account Stonks runs as:

```powershell
cd C:\Git\Stonks
powershell -ExecutionPolicy Bypass -File deploy\pc\winsw\install-service.ps1
```

The script downloads WinSW 2.12.0 and checks its SHA-256, copies the service files to `C:\ProgramData\StonksService`, and registers the service. WinSW asks for the account and its password. Answer yes when it asks to grant "log on as a service". Windows keeps the password; no file holds it. The script then turns the `Stonks app` task off, so two apps never fight over port 8001. If the app still runs from the task, the script says so. Restart it from the console (Operations, Prepare for restart), stop the task once it shows Drained, then run `Start-Service StonksApp`. Paths and the port are parameters (`-FallbackLauncher`, `-EnvFile`, `-AppLog`, `-Port`, `-DeployHome`).

| Do | Command |
|----|---------|
| Start | `Start-Service StonksApp` |
| Stop (drains first) | `Stop-Service StonksApp` |
| Is it up? | `Get-Service StonksApp`, `curl http://127.0.0.1:8001/api/health/ready` |
| Wrapper log | `C:\ProgramData\StonksService\logs\` |
| App log | `C:\Git\Stonks\data\eodhd\app.log` |
| Remove | `powershell -ExecutionPolicy Bypass -File deploy\pc\winsw\uninstall-service.ps1` (admin) |

**The stop.** `stop-app.ps1` asks the app to drain with the deploy token (`STONKS_DEPLOY_TOKEN` in `.env`, else `STONKS_API_TOKEN`). A refused drain (a trading run is due) is asked again a minute later. Once drained, the app exits by itself and the service ends. A release without the drain API is stopped the way `Stop-ScheduledTask` did. A Windows shutdown cannot wait for a drain, so shut down when nothing runs.

**Fallback.** `uninstall-service.ps1` removes the service and turns the `Stonks app` task back on. The task and `data\run-app.ps1` keep working as before.

### 4. First sign-in

The app has no user until you make one. Stop the task (the app holds the lake), then run once:

```powershell
$env:STONKS_DATA_DIR = 'C:/Git/Stonks/data/eodhd'
uv run stonks users bootstrap --email you@example.com
```

Start the task again, open `http://127.0.0.1:8001`, sign in and set up the second factor.

### 5. Upgrade

With the deployer installed (section 8), an upgrade needs no hands. Every update follows this order:

1. Drain: new work is held and the backfill pauses between two write batches. Before an update that changes the lake, the app first links the bar files for the backup while it still works.
2. Back up what the update can change, and verify the copy. An update without a database change takes no backup.
3. Start the new version and check its health. The backfill resumes by itself.
4. Keep that backup until the new version has passed one full trading day.

**How long the backup stays.** A full trading day is one New York session that opened after the update. Health must run during it or after it, with no failed run from the open up to and including the first run after the close. Until then neither the backup retention, `stonks backup prune` nor the deployer's own cleanup removes the backup. `stonks backup list` marks it "kept: from before an upgrade still on trial". A failed health run, or a day the app was off, means the next trading day counts instead. The nightly backup job checks this, so a backup goes on the first night after a clean day at the earliest.

Without the deployer, one command does the same (REQ-OPS-DEP-18):

```powershell
uv run python -m tools.upgrade --to v1.2.0 --server http://127.0.0.1:8001
```

It drains the app (the backfill parks and goes on by itself after the start, and the drain refuses while the intraday engine runs), stops it, takes a verified backup into `upgrades` beside the backups, checks out the tag, runs `uv sync --frozen` and `stonks db init`, starts the app and waits up to 180 s for `/api/health`. When a step fails or health does not answer in time it goes back: the previous tag, its packages, the backup restored over the live data (the data it replaces is moved aside, never deleted) and a second health check. It needs `STONKS_CLI_TOKEN` for the drain. `--stop` and `--start` take the PowerShell that stops and starts your app when it is not the `StonksApp` service, for example `--stop "Stop-ScheduledTask -TaskName 'Stonks app'"`. When the install uses optional extras, name each one with `--extra`, for example `--extra sftp`: `uv sync` removes the extras it is not told about. Every command runs without a window. Exit codes: 0 upgraded, 1 refused before anything changed, 2 rolled back, 3 the rollback failed too.

The nightly retention never looks in `upgrades`. Remove that backup by hand once the new version has run through a full trading day with clean health runs.

By hand, step by step:

1. Pause the backfill so it stops between two write batches: `uv run stonks ingest backfill pause --reason "upgrade" --server http://127.0.0.1:8001` (needs an admin's personal API token in `STONKS_CLI_TOKEN`). Then run `uv run stonks ops drain --reason "upgrade" --server http://127.0.0.1:8001`, and stop the task (`Stop-ScheduledTask`) once it says `drained`. The app remembers the pause, so resume it after the upgrade with `backfill resume --reason "upgraded"`.
2. Take a backup: `uv run stonks backup backup --no-prune` with `STONKS_DATA_DIR` set and the app stopped. It is verified before it is kept.
3. `git checkout <new tag>` and `uv sync`.
4. Start the task. The script runs `stonks db init`, which applies new migrations, then starts the app. Then `uv run stonks ingest backfill resume --reason "updated" --server http://127.0.0.1:8001`.

DuckDB 2.0 writes files that DuckDB 1.5 cannot open. Keep the backup from before the upgrade until the new version has run through one full trading day with clean health runs. Nothing holds a backup taken by hand, so copy it out of the backup folder first: the next nightly backup may prune it.

### Off-machine copies

The nightly backup lands on the same disk. Turn on the encrypted copy to a B2 or R2 bucket, with its monthly restore drill: [operations.md](operations.md#backups-off-the-machine). Recovery targets: at most 24 hours of data lost, the app back within 4 hours.

### 6. Phone access with Tailscale

The app stays on `127.0.0.1:8001`. Tailscale's own HTTPS proxy, `tailscale serve`, puts it on your tailnet. Only your devices reach it, with a real `*.ts.net` certificate. Nothing opens to the internet, and no router port opens.

```mermaid
flowchart LR
  P[Phone<br/>Tailscale app] -- tailnet, WireGuard --> S["tailscale serve<br/>https://pc.tailnet.ts.net"]
  S -- "http://127.0.0.1:8001" --> A[stonks serve]
```

1. Install Tailscale for Windows from [tailscale.com/download](https://tailscale.com/download/windows). The installer asks for admin rights once.
2. Sign in: `tailscale up --unattended`. `--unattended` keeps the tailnet up when nobody is signed in to Windows.
3. In the admin console, **DNS**, turn on **MagicDNS** and **HTTPS certificates**. `tailscale serve` also prints a link to turn them on if they are off.
4. Put the app on the tailnet:

   ```powershell
   tailscale serve --bg --https=443 http://127.0.0.1:8001
   tailscale status --json | ConvertFrom-Json | ForEach-Object { $_.Self.DNSName }   # your name, for example pc.tailnet.ts.net.
   ```

5. Add two lines to `.env` at the repo root, with your name (no trailing dot), then restart the `Stonks app` task once:

   ```dotenv
   STONKS_API_ALLOWED_HOSTS=pc.tailnet.ts.net
   STONKS_NOTIFY_PUBLIC_BASE_URL=https://pc.tailnet.ts.net
   ```

6. On the phone, install the Tailscale app and sign in with the same account. Open `https://pc.tailnet.ts.net`, sign in to Stonks and add it to the home screen.

Why the two lines:

| Setting | Why |
|---------|-----|
| `STONKS_API_ALLOWED_HOSTS` | `tailscale serve` passes the phone's `Host` header (`pc.tailnet.ts.net`). The API answers only names it knows and returns `400` for any other ([security.md](security.md#allowed-hosts)). |
| `STONKS_NOTIFY_PUBLIC_BASE_URL` | Absolute links in Telegram and email messages point at this address. |

Nothing else changes:

- **Forwarded headers.** `tailscale serve` connects from `127.0.0.1` and sets `X-Forwarded-For` and `X-Forwarded-Proto: https`. `127.0.0.1` is already in `[api].trusted_proxies`, so the login limit and the audit log see the phone's tailnet address.
- **Cookies and CSRF.** The session cookie is `Secure`, which HTTPS satisfies. The CSRF check is a token, not an origin, so it needs no setting.
- **CSP, the PWA and web push** are same-origin and work on the `ts.net` address. On an iPhone, web push needs the console added to the home screen first (iOS 16.4 or later). A phone subscribes from the `ts.net` address, so turn on notifications there too.
- `http://127.0.0.1:8001` on the PC keeps working.

Good to know:

- The tailnet machine key expires after 180 days by default. For this PC, choose **Disable key expiry** in the admin console, **Machines**.
- The certificate's name (`pc.tailnet.ts.net`) is published in public certificate logs. The console itself stays reachable only from your tailnet.
- Never use `tailscale funnel` for Stonks. Funnel puts the login page on the public internet.

| Do | Command |
|----|---------|
| Check | `tailscale serve status` |
| Stop serving the console | `tailscale serve --https=443 off` |
| Leave the tailnet | `tailscale down` |
| Remove everything | `tailscale serve reset`, then uninstall Tailscale in Windows Settings, Apps |

### 7. Daily jobs

The app runs the scheduler itself when the start script sets `STONKS_SCHEDULER_BACKEND = 'in_process'` (or `[scheduler] backend = "in_process"` in a local config), and the jobs (tick, health, backup, `backfill_topup` once the backfill is done) run inside `stonks serve`. See [operations.md](operations.md#local-pc). Backups then use `stonks backup` and any file-sync tool for an off-machine copy.

The Windows service runs the same app, so in-process jobs run while nobody is signed in. See [Run it as a Windows service](#run-it-as-a-windows-service).

The owner's PC moves on from the service to [Home PC with Compose](#home-pc-with-compose) (CTR1). Until the cutover the service stays the way the app runs.

### 8. Automatic deploys: install the deployer

The deployer installs every green `main` commit by itself (see [Automatic deploys on the home PC](#automatic-deploys-on-the-home-pc)). It is one Python process, `stonks-deploy`, kept alive by a hidden task. It needs no admin rights, opens no port and reads only public data from GitHub.

```mermaid
flowchart LR
  S["task 'Stonks deployer'<br/>supervisor.ps1"] --> D[stonks-deploy run]
  D -- "git ls-remote, checks API" --> G[(GitHub main)]
  D -- "build, rehearse" --> R["releases\<sha>"]
  D -- "drain, backup, exit<br/>(deploy token)" --> A
  T["task 'Stonks app'<br/>bin\run-app.ps1 loop"] --> A["stonks serve<br/>from releases\<sha>"]
  A --> DATA[("data\eodhd<br/>unchanged")]
```

**Files.** Everything lives in the deploy home, `%LOCALAPPDATA%\StonksDeploy`, as plain files and folders (no junctions):

| Path | What |
|---|---|
| `deploy.toml` | Settings, from [`deploy/pc/deploy.example.toml`](../deploy/pc/deploy.example.toml). No secrets. |
| `mirror.git\` | A bare clone of the public repository |
| `releases\<sha>\` | One built release per commit: source, `.venv`, `web\dist` |
| `current.json`, `previous.json` | Which release runs, and the one before |
| `state.json`, `history.jsonl` | What the deployer does now, and one line per update. The Deploys page reads them. |
| `backup_retry.json` | The last backup failed: why, and when the next try is. A good backup removes it. |
| `control\inbox\` | Commands from the console and the CLI |
| `control\hold`, `control\stop` | The launcher waits while one exists |
| `bin\` | `supervisor.ps1`, `run-app.ps1`, `restart-app.ps1` |

The env file (`C:\Git\Stonks\.env`) and the data folder (`C:\Git\Stonks\data\eodhd`) stay where they are. Every release uses them.

**Install** (once, no admin):

1. The app must run a version with the drain (Operations, Deploys shows Restart Stonks).
2. An admin makes the deploy token: Profile, API tokens, permission **Deployer** only. Save it in a file for a moment, for example `token.txt`. Without a console session, the shell can make it while the app is stopped: `stonks users deploy-token --email <admin email> --out token.txt` (Deployer only, never printed, kept in the audit log).
3. Run the installer. It creates the deploy home, clones the repository, builds its own copy, adds `STONKS_DEPLOY_TOKEN` to `.env` without printing it, and registers the hidden task `Stonks deployer`, paused:

   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\Git\Stonks\deploy\pc\install.ps1 -Register -TokenFile token.txt
   Remove-Item token.txt
   ```

**Cutover** (once, at a quiet time, no tick due). The first switch from the dev checkout to a release folder. This one stop is done by hand:

1. Drain the app: `uv run stonks ops drain --reason "cutover" --server http://127.0.0.1:8001`. It waits until no unit is in flight and no job runs, and refuses while a tick or a submit window is due. Once it says `drained`, stop the task: `Stop-ScheduledTask -TaskName 'Stonks app'`.
2. Point the app task at the launcher loop. This saves the old task first:

   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\Git\Stonks\deploy\pc\install.ps1 -RepointAppTask
   ```

3. Install the newest green `main` commit while the app is stopped: `stonks-deploy cutover --reason "first release"`. It builds and rehearses the release, reads (read only) which migrations the stopped stores hold, backs up what the release would change (a state snapshot when only state migrations are new, otherwise a full verified backup), writes `current.json` and starts the task. The health gate then checks it like any update. The backfill resumes by itself (its saved wish).
4. Resume automatic deploys: `stonks-deploy resume` (or Resume on the Deploys page).

If that first release fails its health check and changed no database, the deployer goes back to the dev checkout by itself: the failed release stops, the `Stonks app` task gets its saved action back and starts, and you can try the cutover again from step 2. If it did change the database, the app stays stopped as after any such update. Once the first release passed, the dev checkout is never a release and never a rollback target.

After the cutover, agent work in `C:\Git\Stonks` (edits, branch switches, `uv sync`) never changes the running app.

**One update, step by step.** The deployer polls `main` every 30 s and waits 2 minutes with no newer merge, so a burst of merges is one update. It waits for the checks `test`, `ui` and `e2e` on the `main` commit itself. A docs-only change restarts nothing. Then:

1. Checks memory and disk (10 GB). The new release needs 8 GB once the old one has exited. The old app's own memory comes back then, so it counts, less a 1 GB margin. The build runs beside the old app, so the memory free right now must also cover the build (about 3 GB) plus 2 GB that always stays free. The waiting message names every figure.
2. Builds the release while the app keeps serving. The console build takes the shared heavy-job lock (the folder `%TEMP%\stonks-heavy.lock`) and runs at low priority. A lock older than 45 minutes is taken over, also when another tool left it as a plain file.
3. Rehearses it: migrations on a copy of the latest state backup, then a serve on port 8011 with a scratch data folder. No secret is passed to the rehearsal.
4. Asks the app whether it is safe. A trading run due within 15 minutes, a submit window, the intraday engine or a restore puts the update off. So does a trading run due before the whole update could end: about 25 minutes, or about 7 and a half hours for an update that changes the market data file and backs it up first. A running lab run puts it off too, unless an admin pressed Deploy now. An app that is still starting (after a reboot its `db init` can take minutes, and `serve` needs a moment more before it answers) also puts the update off: the deployer never switches `current.json` under it, because the launcher only reads it again once that app exits. Before the build the update just waits. At the drain step it waits up to the db init plus health limits (11 minutes by default) for the app to serve, then drains and restarts it as usual. The reason shows on the Deploys page and in the journal.
5. Drains the app: new jobs are held, running work reaches a safe point, nothing is killed. If the drain is not done in 10 minutes it is lifted and the update put off.
6. Backs up what the release can change. No new migration: no backup, a rollback just starts the previous release. Only state migrations: once the app has exited, the deployer copies `state.sqlite` into `snapshots\state-<deploy id>` in the deploy home (seconds). A lake migration: a full verified backup through the app, in two parts. **Before** step 5 the app links the bar files for it while it still works (`bars.spare`, see [operations.md](operations.md#backups-and-restore)), and the deployer then asks again whether a restart is safe. **After** the drain the backup links only what changed since, copies the two databases and checks itself, which takes minutes.

   The deployer watches how far the backup is. One that stands still for 20 minutes (`backup_stall_seconds`) has failed. One that moves may go on, up to 1 hour while the app is drained (`backup_timeout_seconds`) and up to 6 hours before the drain (`backup_prepare_timeout_seconds`).

   Then the backup is checked. A version from 2026-12-14 on confirms the check its backup job made before it kept the backup, at once. An older version would check again inside one request, and the app ends every request after 120 s, too short for a large lake. So for an older version the deployer runs that version's own `stonks backup verify <id>` itself, hidden, while the app stays drained. It may take up to 6 hours (`backup_verify_timeout_seconds`). Its output goes to `logs\backup-verify.log` in the deploy home. A failed check fails the backup.

   After a failed backup the running version goes on, and no update tries another backup for 1 hour, then 2, 4 and at most 12 (`backup_retry_minutes`, `backup_retry_max_minutes`), also when something new is merged. The reason and the time of the next try show on the Deploys page. Deploy now does not wait. Each figure can be set in `deploy.toml`.
7. The drained app exits by itself (code 75). The deployer waits until the port is free and the process has ended. If the app still runs 60 s later nothing is killed: it finishes its shutdown, the update is put off and admins are told. Then the deployer switches `current.json`, and the launcher starts the new release.
8. Health gate: `/api/health` answers within 60 s, the app reports the new commit with every migration applied, and stays healthy for 2 minutes. Then held and parked work resumes and admins get a notice listing it.

If the gate fails and the release changed no database, the previous release starts again by itself. When the app already serves the previous release and is healthy (the new one never started), the rollback only moves the pointers back and leaves the app running. If the previous release fails its health gate too, admins get an alert and the deployer tries it again after 5, 10, 20 and then at most 60 minutes, until it passes or a newer version installs (`rollback_retry_minutes` and `rollback_retry_max_minutes` in `deploy.toml`). If it did change one, the app stays stopped and admins get a Telegram alert with two ways out: merge a fix (it installs by itself), or restore the backup taken before the update:

```powershell
stonks-deploy rollback --restore <backup id> --reason "bad migration"   # asks you to type RESTORE AND ROLL BACK; a state-... id puts the snapshot back
```

Either way the restored data is made safe first: everybody signs in again, and portfolios at a broker stay halted until a reconcile passes ([operations.md](operations.md#what-a-restore-does-to-the-restored-data)). When the previous release cannot do that to a state snapshot, the snapshot is not put back, the data stays as it was and the app stays stopped.

The command is recorded in the deploy history. The app writes it to the audit log (`deploy.restore_rollback`, with the Windows account, the backup and the reason) as soon as it is up.

**Restart without losing anything.** Use this, never `Stop-ScheduledTask`:

```powershell
powershell -File "$env:LOCALAPPDATA\StonksDeploy\bin\restart-app.ps1" -Reason "settings change"
```

**CLI.** `stonks-deploy` runs from the deployer's own copy (`deployer.json` names it), for example `& "$env:LOCALAPPDATA\StonksDeploy\deployer\<sha>\.venv\Scripts\stonks-deploy.exe" status`:

| Command | What |
|---|---|
| `status [--json]` | Phase, running release, what it waits for, the last updates |
| `pause --reason R` / `resume` | Stop or restart automatic updates; survives every restart |
| `deploy-now --reason R [--sha S] [--checkpoint-jobs]` | Install now; still drains and waits for lab runs unless `--checkpoint-jobs` |
| `restart --reason R` | Drain, restart the same release, resume |
| `rollback --reason R` | Back to the previous release, when no database change came since |
| `rollback --restore ID --reason R` | Restore a backup and start the previous release (failed-down only) |
| `cutover --reason R [--sha S]` | Once: install a release while the app is stopped (see Cutover) |
| `self-check` | Check this copy can run |

**Owner controls.**

| Want | Console | On the PC |
|---|---|---|
| Pause automatic updates | Deploys page, Pause | `stonks-deploy pause --reason R` |
| Install now | Deploys page, Deploy now | `stonks-deploy deploy-now --reason R` |
| Roll back | Deploys page, Roll back | `stonks-deploy rollback --reason R` |
| Restart safely | Deploys page, Restart | `restart-app.ps1 -Reason R` or `stonks ops restart --reason R` |

**Sign-out and Windows updates.** The app runs in your Windows session. Signing out, or a restart Windows forces, still ends it at once, and work in flight is recorded as interrupted. Before you sign out or restart Windows, run `uv run stonks ops drain --reason "sign out"` and wait until it says `drained`.

**Uninstall.** Removes the deployer task; the app keeps running. It refuses while an update runs. `-RestoreAppTask` puts back the app task saved at the cutover. The deploy home is kept:

```powershell
powershell -ExecutionPolicy Bypass -File C:\Git\Stonks\deploy\pc\uninstall.ps1 -RestoreAppTask
```

**If something looks stuck.** `stonks-deploy status` says what it waits for. The logs are `logs\deployer.log` and `logs\supervisor.log` in the deploy home. A deployer that crashes 3 times in 10 minutes after a self-update is replaced by its previous copy, and admins are told. One that fails its self-check never takes over, and admins are told that too. A command that runs over its time limit is ended with everything it started. A deployer that shows no sign of life for 15 minutes (an hour inside a deploy step, plus the time limit of the command it runs) ends itself with exit code 5, the supervisor starts it again, and it goes on from its journal.

**The deployer updates itself.** After a deploy that changes `src/stonks/autodeploy/` since the commit the deployer runs, the deployer self-checks the new release's copy, points `deployer.json` at it and exits with code 3. The supervisor starts the new copy at once. Between deploys the deployer also catches up with the running release once, so a hand-over missed earlier is made up. `stonks-deploy status` shows:

```text
deployer 6e8ff20, started 2026-12-12 10:44 UTC, last updated itself 2026-12-12 10:44 UTC
self-update done for 6e8ff20 at 2026-12-12 10:44 UTC
```

A skipped or failed self-update shows its reason on the second line. While the deployer runs older code than the app and its own code changed in between, status, `state.json` and the Deploys page show a warning. If a self-update fails, the line says why. If the supervisor put the previous copy back, see `logs\supervisor.log`.

**Moving a stuck deployer by hand.** Deployers built before 2026-12-12 cannot hand over by themselves: their self-check call was refused, so every hand-over failed without a word. Move them once. Wait until `stonks-deploy status` shows phase `idle` or `quiet`, then:

```powershell
git -C C:\Git\Stonks pull
powershell -ExecutionPolicy Bypass -File C:\Git\Stonks\deploy\pc\install.ps1
Stop-ScheduledTask -TaskName 'Stonks deployer'
$old = (Get-Content -Raw "$env:LOCALAPPDATA\StonksDeploy\deployer.pid" | ConvertFrom-Json).pid
Get-Process -Id $old -ErrorAction SilentlyContinue | Stop-Process   # only if the old deployer outlived its task
Start-ScheduledTask -TaskName 'Stonks deployer'
```

`stonks-deploy status` then shows the new build on its `deployer` line.

`install.ps1` builds main into `deployer\<sha>` and points `deployer.json` at it. It never touches the app. Restarting the deployer task only restarts the deployer; the app keeps serving, and a deploy cut short resumes from its journal.

## Automatic deploys on the home PC

When a pull request merges into `main`, the PC installs the new version by itself once its checks on `main` pass. Nothing running is lost: every restart first lets running work reach a safe point, parks it, and resumes it after. The design is [design/auto-deploy.md](design/auto-deploy.md). Installing the deployer is in [Local PC without Docker](#local-pc-without-docker).

```mermaid
flowchart LR
  M[Merge to main] --> C["Checks on main<br/>test, ui, e2e"]
  C -->|green| D["Deployer on the PC<br/>polls every 30 s"]
  D --> B[Build and try the new version]
  B --> R["Drain, back up,<br/>restart on the new version"]
  R --> H{Healthy?}
  H -->|yes| OK[Deployed, notice to admins]
  H -->|no| RB[Back to the previous version]
```

Only a commit already on `main` with green checks can reach the PC. The deployer pulls; nothing on the internet can push to it.

### Turn it on

The deployer and the app share one folder, the deploy home (for example `%LOCALAPPDATA%\StonksDeploy`). Tell the app where it is, in local config or the environment the launcher sets:

```toml
[deploy]
home = "C:/Users/you/AppData/Local/StonksDeploy"   # or STONKS_DEPLOY_HOME
```

While `home` is empty, automatic deploys are off and the Deploys page says so.

The deployer talks to the app with its own API token. An admin makes it on Profile, API tokens, with only the **Deployer** permission (`deploy_agent`). That token can read whether the app is ready for a restart, drain it, back it up, send update notices and write its own audit records, and nothing else. No person and no other token can read the readiness answer.

### The Deploys page

System, Schedule, then **Deploys** (or search "Deploys"). Admins only.

| Part | What it shows |
|---|---|
| Now | The running version (pull request, title, short commit), since when, what the deployer is doing, and the next version |
| Waiting | Why an update is put off, for example "lab run 'Momentum' is running" or a trading run due soon |
| Control | Pause, Resume, Deploy now and Roll back, each with a reason |
| Last 30 days | Deploys, median time from merge to running, share of failed changes, median time to restore |
| History | The last 50 updates with their result: Deployed, Rolled back, Failed and stopped, Put off, Skipped, Superseded, Docs only, Aborted |

Every button writes an audit log entry and drops a command the deployer picks up within a minute. Its answer (done or refused, and why) shows under Control.

- **Pause** stops automatic updates until someone resumes, across restarts. The deployer keeps watching `main`.
- **Deploy now** installs the newest green version without waiting for more merges. It still waits for lab runs and never restarts during a trading run or a submit window.
- **Roll back** returns to the previous version and asks for a code. It is offered only when the running version made no database change since. Otherwise the page says so: restore the backup taken before the update on the PC with `stonks-deploy rollback --restore <backup id>`.

Deploy now and Roll back are refused while an update is already running, with the step it is on.

### Notices

Admins get a notice when an update starts, is done, is put off or skipped, fails, rolls back, or leaves the app stopped. They are their own category, **Updates**, in Notifications, Alert settings, so you can send them to Telegram only or turn push off for them. The done notice lists what the restart paused and resumed. While the app is down the deployer sends Telegram itself to the admins whose chats are linked.

### Version and health

The version the app runs (for example `Stonks 1.0.0 · abc1234 (#112)`) shows at the foot of every page and on the Dashboard. The Dashboard's checks warn when an update left the app stopped, when no update has installed for 24 hours because each was put off or skipped, or when the deployer has not reported for 15 minutes.

| Setting in `[deploy]` | Default | What it does |
|---|---|---|
| `home` | empty | The deploy home; empty turns automatic deploys off |
| `drain_max_minutes` | 10 | A restart that cannot drain in this time is put off; nothing is stopped |
| `drain_expiry_minutes` | 15 | A drained app nobody restarts goes back to work by itself |
| `trading_lead_minutes` | 15 | A trading run due this soon puts a restart off |
| `long_jobs` | `wait` | `wait` for lab runs, or `checkpoint` them after the current trial |
| `deployer_stale_minutes` | 3 | The Deploys page says the deployer is down |
| `health_deployer_minutes` | 15 | Health warns that the deployer is silent |
| `health_waiting_hours` | 24 | Health warns that updates have waited this long |
