#!/usr/bin/env bash
# Shared helpers for deploy.sh, rollback.sh and the backup scripts.
# Source it; do not run it. Expects DEPLOY_DIR to be set by the caller.

ALPINE_IMAGE="alpine:3.22"

log() { printf '%s %s: %s\n' "$(date -u +%FT%TZ)" "${LOG_TAG:-stonks}" "$*" >&2; }

# Keys that only the backup tool and the host scripts read. They live in
# deploy/backup.env, which only the restic container gets, never in
# deploy/.env, which every app container gets (docs/deploy.md).
BACKUP_ENV_KEYS="RESTIC_REPOSITORY RESTIC_PASSWORD AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION B2_ACCOUNT_ID B2_ACCOUNT_KEY HC_PING_BACKUP HC_PING_RESTORE_TEST HC_PING_HOST"

# Turn the raw text after KEY= into its value, the way Compose reads an
# env_file: 'single quotes' keep the text as it is, "double quotes" take
# backslash escapes, and an unquoted value ends at a " #" comment.
env_unquote() {
	local raw="$1" out="" ch i=0
	raw="${raw#"${raw%%[![:space:]]*}"}"
	case "$raw" in
	\'*)
		raw="${raw#\'}"
		printf '%s' "${raw%%\'*}"
		;;
	\"*)
		raw="${raw#\"}"
		while [ "$i" -lt "${#raw}" ]; do
			ch="${raw:i:1}"
			if [ "$ch" = '"' ]; then
				break
			elif [ "$ch" = "\\" ] &&[ $((i + 1)) -lt "${#raw}" ]; then
				i=$((i + 1))
				ch="${raw:i:1}"
				case "$ch" in
				n) ch=$'\n' ;;
				r) ch=$'\r' ;;
				esac
			fi
			out+="$ch"
			i=$((i + 1))
		done
		printf '%s' "$out"
		;;
	*)
		sed -E 's/[[:space:]]+#.*$//; s/[[:space:]]+$//' <<<"$raw" | tr -d '\n'
		;;
	esac
}

# Read one KEY=value from a file without sourcing it: file_get FILE KEY [default].
file_get() {
	local file="$1" key="$2" default="${3:-}" line
	line="$(grep -E "^${key}=" "$file" 2>/dev/null | tail -n 1 || true)"
	if [ -n "$line" ]; then
		env_unquote "${line#*=}"
	else
		printf '%s' "$default"
	fi
}

# Read one KEY=value from deploy/.env.
env_get() { file_get "$DEPLOY_DIR/.env" "$@"; }

# True when a backup value is empty or still a placeholder from
# backup.env.example, so it does not count as set. The old "change-me"
# password is a real (weak) password that encrypts old snapshots, so it counts.
backup_placeholder() {
	case "$1" in
	"" | *your-bucket*) return 0 ;;
	esac
	return 1
}

# True when deploy/backup.env holds a real value for KEY. A line copied
# from the example, empty or a placeholder, does not count.
backup_env_has() {
	! backup_placeholder "$(file_get "$DEPLOY_DIR/backup.env" "$1")"
}

# Read a backup key: deploy/backup.env first, then deploy/.env (the old
# layout, before migrate-backup-env.sh).
backup_env_get() {
	local key="$1" default="${2:-}" value
	if backup_env_has "$key"; then
		file_get "$DEPLOY_DIR/backup.env" "$key"
		return 0
	fi
	value="$(env_get "$key")"
	if backup_placeholder "$value"; then
		printf '%s' "$default"
	else
		printf '%s' "$value"
	fi
}

# Backup keys that still have a value in deploy/.env (the old layout).
legacy_backup_keys() {
	local key
	for key in $BACKUP_ENV_KEYS; do
		[ -n "$(env_get "$key")" ] && printf '%s\n' "$key"
	done
	return 0
}

# Warn while deploy/.env still holds backup secrets: every app container
# can read them there. warn_legacy_backup_env [log|notify].
warn_legacy_backup_env() {
	local how="${1:-log}" keys text
	keys="$(legacy_backup_keys | tr '\n' ' ')"
	[ -n "$keys" ] || return 0
	text="deploy/.env still holds backup secrets (${keys% }), so the app containers can read them. Move them to deploy/backup.env with deploy/scripts/migrate-backup-env.sh, then run docker compose up -d"
	if [ "$how" = notify ]; then
		notify warning "$text"
	else
		log "warning: $text"
	fi
}

# Run the restic container. On the old layout, the backup keys still in
# deploy/.env (and not set in backup.env) go to the container by name from
# this shell's environment, so they never show on a command line.
restic_run() {
	(
		args=()
		for key in $(legacy_backup_keys); do
			backup_env_has "$key" && continue
			export "$key=$(env_get "$key")"
			args+=(-e "$key")
		done
		compose --profile backup run --rm -T "${args[@]}" restic "$@"
	)
}

# Write KEY=value into deploy/.env (replace or append).
env_set() {
	local key="$1" value="$2"
	if grep -qE "^${key}=" "$DEPLOY_DIR/.env"; then
		sed -i "s|^${key}=.*|${key}=${value}|" "$DEPLOY_DIR/.env"
	else
		printf '%s=%s\n' "$key" "$value" >>"$DEPLOY_DIR/.env"
	fi
}

data_path() { env_get STONKS_DATA_PATH /srv/stonks/data; }
snapshot_dir() { printf '%s/snapshots' "$(dirname "$(data_path)")"; }

compose() { docker compose --project-directory "$DEPLOY_DIR" "$@"; }

# Services that must be running: api, caddy, and scheduler and lab-worker
# when their profiles are on.
expected_services() {
	local profiles
	profiles=",$(env_get COMPOSE_PROFILES),"
	printf 'api
caddy
'
	case "$profiles" in
	*,scheduler,*) printf 'scheduler
' ;;
	esac
	case "$profiles" in
	*,lab-worker,*) printf 'lab-worker
' ;;
	esac
}

# Stop / start the writers of /data: api, and scheduler and lab-worker when
# enabled (the lab worker writes job state to state.sqlite and snapshots to
# /data/lab_tmp, so a snapshot or restore must not run under it).
stop_writers() {
	local svcs
	mapfile -t svcs < <(expected_services | grep -v caddy)
	compose stop "${svcs[@]}"
}
start_writers() {
	local svcs
	mapfile -t svcs < <(expected_services | grep -v caddy)
	compose start "${svcs[@]}"
}

# read_override --override REASON: sets override_reason for deploy.sh and
# rollback.sh. Returns 2 without a reason.
read_override() {
	# shellcheck disable=SC2034 # read by the caller
	override_reason="${2:-}"
	if [ -z "${override_reason//[[:space:]]/}" ]; then
		log "--override needs a reason, for example: --override \"the app hangs\""
		return 2
	fi
}

# Before api is stopped for a deploy or a rollback: ask the running app to
# drain (REQ-OPS-DEP-17). drain_app WHAT [OVERRIDE_REASON]. The app refuses
# while approved tickets are in or near their submit window, a trading run is
# due or the intraday engine runs. Lab runs park after their current trial.
# Runs `stonks ops drain` inside the api container, with STONKS_CLI_TOKEN from
# .env, like the nightly backup.
#
# Returns 0 when the app is drained, or when the api does not run at all.
# Returns 1 when the app refused or could not answer, unless a person gave an
# override reason. The app keeps that reason in its audit log when it answers,
# and deploy-overrides.log next to the data folder always gets it.
drain_app() {
	local what="$1" override="${2:-}" running args
	if ! running="$(compose ps --status running --services)"; then
		log "docker did not say what runs"
		running=unknown
	elif ! grep -qx api <<<"$running"; then
		log "the api does not run, so there is nothing to drain"
		return 0
	fi
	if [ -n "$override" ]; then
		printf '%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$what" "${override//[$'\n\r\t']/ }" \
			>>"$(dirname "$(data_path)")/deploy-overrides.log"
	fi
	if [ "$running" != unknown ]; then
		if compose exec -T api python -c \
			"import stonks.cli_ops as c; raise SystemExit(not hasattr(c, 'drain'))" >/dev/null 2>&1; then
			args=(--reason "$what" --checkpoint-jobs --server http://127.0.0.1:8000)
			[ -z "$override" ] || args+=(--override-reason "$override")
			if compose exec -T api stonks ops drain "${args[@]}" >&2; then
				return 0
			fi
		else
			log "the running version cannot say whether trading runs"
		fi
	fi
	if [ -n "$override" ]; then
		notify warning "$what goes on without a drain: override by an admin, see deploy-overrides.log"
		return 0
	fi
	log "refused: $what did not start and nothing was stopped. Wait until the trading run, the submit window or the intraday engine is over and run it again, or add --override \"why it cannot wait\""
	return 1
}

# Prints the expected services that are not running (empty = all fine).
missing_services() {
	local running svc
	running="$(compose ps --status running --services 2>/dev/null || true)"
	for svc in $(expected_services); do
		grep -qx "$svc" <<<"$running" || printf '%s
' "$svc"
	done
}

# Ping a healthchecks.io-style URL: ping <url> [fail|start]. Empty URL = no-op.
ping_hc() {
	local url="$1" suffix="${2:-}"
	[ -n "$url" ] || return 0
	[ -n "$suffix" ] && url="$url/$suffix"
	curl -fsS -m 10 --retry 3 -o /dev/null "$url" || log "ping failed: ${url%%/*}//***"
}

# Post a one-line alert to the chat webhook (STONKS_NOTIFY_WEBHOOK_URL).
notify() {
	local level="$1" text="$2" url
	url="$(env_get STONKS_NOTIFY_WEBHOOK_URL)"
	log "$level: $text"
	[ -n "$url" ] || return 0
	local body
	body="$(printf '{"level":"%s","title":"stonks ops","message":"%s","text":"[%s] %s"}' \
		"$level" "$text" "$level" "$text")"
	curl -fsS -m 10 -H 'Content-Type: application/json' -d "$body" -o /dev/null "$url" ||
		log "webhook failed"
}

# Check an image's build provenance before it runs (REQ-OPS-CI-12): pull
# it, take the digest the registry gave, and ask `gh attestation verify`
# whether a GitHub workflow of the expected owner built exactly those
# bytes. The owner is STONKS_PROVENANCE_OWNER, else the <owner> of a
# ghcr.io/<owner>/... image. STONKS_VERIFY_PROVENANCE=false (in the
# environment or deploy/.env) skips the check with a warning, for an image
# built by hand or a rollback while GitHub is down.
# verify_provenance IMAGE:TAG -> 0 verified (or skipped), 1 refused.
verify_provenance() {
	local ref="$1" switch owner digest
	switch="${STONKS_VERIFY_PROVENANCE:-$(env_get STONKS_VERIFY_PROVENANCE true)}"
	if [ "$switch" = false ]; then
		notify warning "provenance check skipped for $ref (STONKS_VERIFY_PROVENANCE=false)"
		return 0
	fi
	owner="$(env_get STONKS_PROVENANCE_OWNER)"
	if [ -z "$owner" ]; then
		case "$ref" in
		ghcr.io/*/*)
			owner="${ref#ghcr.io/}"
			owner="${owner%%/*}"
			;;
		esac
	fi
	if [ -z "$owner" ]; then
		log "cannot check the provenance of $ref: set STONKS_PROVENANCE_OWNER in deploy/.env"
		return 1
	fi
	if ! command -v gh >/dev/null 2>&1; then
		log "cannot check the provenance of $ref: install the GitHub CLI (gh) on this server"
		return 1
	fi
	if ! docker pull -q "$ref" >/dev/null; then
		log "cannot pull $ref"
		return 1
	fi
	digest="$(docker image inspect --format '{{index .RepoDigests 0}}' "$ref" 2>/dev/null || true)"
	case "$digest" in
	*@sha256:*) ;;
	*)
		log "$ref has no registry digest, so its provenance cannot be checked"
		return 1
		;;
	esac
	if ! gh attestation verify "oci://$digest" --owner "$owner" --bundle-from-oci >/dev/null; then
		log "the provenance of $digest does not verify for owner $owner"
		return 1
	fi
	log "provenance verified: $digest built by a workflow of $owner"
}

# Tar the whole data volume into snapshots/<name>.tar.gz (services must be stopped).
snapshot_create() {
	local name="$1"
	# The file gets its name only once it is complete and reads back. Half a
	# snapshot must never look like one to restore.
	if ! data_tool snapshot "$name"; then
		log "the snapshot $name failed, the data was not changed"
		return 1
	fi
	log "snapshot $(snapshot_dir)/$name.tar.gz"
}

# Run data-folder.sh in a helper container: it reads and changes /data, which
# belongs to the app's user. Only a restore may write there. Docker refuses a
# second container of the same name, so two scripts never work on the data at once.
data_tool() {
	local access=ro
	case "$1" in unpack | swap | settle) access=rw ;; esac
	mkdir -p "$(snapshot_dir)" || return 1
	docker run --rm --name stonks-data-folder -v "$(data_path):/data:$access" \
		-v "$(snapshot_dir):/snapshots" -v "$DEPLOY_DIR/scripts:/scripts:ro" "$ALPINE_IMAGE" \
		sh /scripts/data-folder.sh /data /snapshots "$@"
}

# Is the data folder there, without a restore that a crash cut short? Only
# looks and changes nothing.
data_whole() {
	# Docker would make a missing folder, and the app would start on it empty.
	[ -d "$(data_path)" ] || {
		log "there is no data folder at $(data_path). Is its disk mounted?"
		return 1
	}
	# The helper container looks where this user cannot.
	if [ -x "$(data_path)" ]; then
		[ ! -e "$(data_path)/.restore" ]
	else
		data_tool whole
	fi
}

# True when nothing that writes to /data runs. No answer from docker counts as
# running.
writers_stopped() {
	local running
	running="$(compose ps --status running --services)" || return 1
	! grep -qxE 'api|scheduler|lab-worker' <<<"$running"
}

# For deploy.sh, rollback.sh and restore.sh, where a person chose the version
# that goes on: finish or undo a restore that a crash cut short, before anything
# reads the data folder or starts on it. An undone one is said out loud, the data
# somebody wanted back is still only in the snapshot. Returns 1 when the folder
# is not whole.
data_ready() {
	local left runbook="docs/runbooks/deploy-failed.md, section 5"
	data_whole && return 0
	[ -d "$(data_path)" ] || return 1
	if ! writers_stopped; then
		log "an earlier restore was cut short and the app runs, or docker did not say. Stop it first: docker compose stop. See $runbook"
		return 1
	fi
	left="$(data_tool settle)" || {
		log "an earlier restore was cut short and could not be cleared up, nothing was moved. Its files are in $(data_path)/.restore. See $runbook"
		return 1
	}
	case "$left" in
	finished) notify warning "an earlier restore was cut short and is complete now: the data is the snapshot's. See $runbook" ;;
	undone) notify error "an earlier restore was cut short, so the snapshot was NOT put back: the data is what it was before. See $runbook" ;;
	*) notify error "an earlier restore was cut short at its very start or end. The data is whole, but check whether the snapshot was put back. See $runbook" ;;
	esac
}

# Before anything is stopped: is there room for a snapshot of the data and for
# unpacking it again? Returns 1 when the answer is no or unknown.
snapshot_room() {
	local room needed free
	room="$(data_tool room)" || room=""
	read -r needed free <<<"$room"
	if ! [[ "$needed" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ ]]; then
		log "could not tell how much room a snapshot of $(data_path) needs. Nothing was stopped"
		return 1
	fi
	if [ "$free" -lt "$needed" ]; then
		log "not enough room: a snapshot, and putting it back if needed, can take $((needed / 1024)) MB and $((free / 1024)) MB is free. Nothing was stopped. Free some room, see docs/runbooks/disk-full.md"
		return 1
	fi
}

# Can the app at tag $1 make restored data safe to start on? An image from
# before that step cannot.
can_secure() {
	STONKS_IMAGE_TAG="$1" compose run --rm --no-deps -T api \
		python -c "import stonks.ops.secure_restored" </dev/null >&2
}

# The same safety step every restore runs, on the unpacked state DB and before
# it is the live one: sessions end, account deletions and token revocations made
# since the snapshot are applied again, and each book at a broker is halted
# until a reconcile passes. The snapshot is the whole folder, so the files of a
# deleted account leave the unpacked copy too. secure_unpacked state|no-state SNAPSHOT TAG
secure_unpacked() {
	case "$1" in
	state) ;;
	no-state)
		log "$2 holds no state DB, so there are no accounts or portfolios to make safe"
		return 0
		;;
	*) return 1 ;;
	esac
	STONKS_IMAGE_TAG="$3" compose run --rm --no-deps -T api \
		python -m stonks.ops.secure_restored --state /data/.restore/unpacking/state.sqlite \
		--replaced /data/state.sqlite --data-dir /data/.restore/unpacking --backup-id "${2%.tar.gz}" </dev/null >&2 ||
		{
			log "$3 could not make the state DB of $2 safe to start on, so it is not put back"
			return 1
		}
}

# Replace the data volume's contents with a snapshot (services must be stopped).
# snapshot_restore FILE [TAG]: TAG is the version that starts on the data next,
# by default the one in .env. It makes the unpacked state DB safe to start on.
# The new files are unpacked next to the old ones first, and the old ones are
# moved to pre-restore-<time> in the data folder, never deleted.
# Returns 1 when the data is still what it was, and 2 when it is not whole:
# then nothing may start on it (docs/runbooks/deploy-failed.md).
snapshot_restore() {
	local file="$1" tag="${2:-$(env_get STONKS_IMAGE_TAG)}" dir stamp left contents
	dir="$(snapshot_dir)"
	stamp="$(date -u +%Y%m%dT%H%M%SZ)"
	[ -f "$dir/$file" ] || {
		log "snapshot $dir/$file not found"
		return 1
	}
	data_ready || return 2
	if ! contents="$(data_tool unpack "$file")" ||
		! secure_unpacked "$contents" "$file" "$tag" ||
		! data_tool swap "$stamp"; then
		left="$(data_tool settle "$stamp")" || {
			log "the restore of $dir/$file failed and could not be undone. The data is in $(data_path), in its .restore folder and in pre-restore-$stamp"
			return 2
		}
		[ "$left" = finished ] || {
			log "$dir/$file was not restored, the data is what it was"
			return 1
		}
	fi
	log "restored $dir/$file. The data it replaced is in $(data_path)/pre-restore-$stamp"
}

# Keep the newest N pre-deploy snapshots.
snapshot_prune() {
	local keep="${1:-5}" dir
	dir="$(snapshot_dir)"
	[ -d "$dir" ] || return 0
	find "$dir" -maxdepth 1 -name 'pre-*.tar.gz' -printf '%T@ %p\n' |
		sort -rn | tail -n +"$((keep + 1))" | cut -d' ' -f2- | xargs -r rm -f
}

# Wait until the api container is healthy, the scheduler runs, and Caddy
# answers /api/health over HTTPS. Returns 1 on timeout.
wait_healthy() {
	local timeout="${1:-180}" waited=0 id status domain bind
	domain="$(env_get STONKS_DOMAIN localhost)"
	bind="$(env_get STONKS_BIND_IP 127.0.0.1)"
	[ "$bind" = "0.0.0.0" ] && bind=127.0.0.1
	while [ "$waited" -lt "$timeout" ]; do
		id="$(compose ps -q api || true)"
		status="$(docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null || echo missing)"
		if [ "$status" = "healthy" ] &&
			[ -z "$(missing_services)" ] &&
			curl -fsS -m 5 -k --resolve "$domain:443:$bind" "https://$domain/api/health" >/dev/null; then
			log "healthy after ${waited}s"
			return 0
		fi
		sleep 5
		waited=$((waited + 5))
	done
	log "not healthy after ${timeout}s (api: $status)"
	compose ps >&2 || true
	compose logs --tail 50 api scheduler >&2 || true
	return 1
}
