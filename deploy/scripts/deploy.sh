#!/usr/bin/env bash
# Deploy one image tag to this server (Phase 14.4).
#
#   pull -> verify provenance -> drain -> stop -> snapshot (+ off-server backup) -> migrate -> start -> health
#                                                \-- any failure: restore snapshot, start previous tag
#
# Usage (on the VM, from anywhere):
#   deploy/scripts/deploy.sh v1.2.3
#   deploy/scripts/deploy.sh v1.2.3 --override "why it cannot wait"
#
# It refuses (exit 4, nothing stopped) while the running app has approved
# tickets in their submit window, a trading run due or the intraday engine
# running, or cannot say so. --override goes on anyway, and its reason is kept
# in the audit log (REQ-OPS-DEP-17).
# The GitHub "Deploy" workflow runs exactly this over SSH.
set -Eeuo pipefail

DEPLOY_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC2034 # read by log() in lib.sh
LOG_TAG=deploy
# shellcheck source=lib.sh
. "$DEPLOY_DIR/scripts/lib.sh"
cd "$DEPLOY_DIR"

tag="${1:?usage: deploy.sh <tag, e.g. v1.2.3> [--override REASON]}"
override_reason=""
case "${2:-}" in
"") ;;
--override) read_override "${@:2}" || exit 2 ;;
*)
	log "unknown argument $2"
	exit 2
	;;
esac
[ -f .env ] || {
	log ".env missing: cp .env.example .env and fill it in"
	exit 2
}
chmod 600 .env
[ ! -f backup.env ] || chmod 600 backup.env
# The example file's old placeholder is a working credential: this token
# signs in as the admin.
if [ "$(env_get STONKS_API_TOKEN)" = "change-me" ]; then
	log "STONKS_API_TOKEN in .env is still the placeholder 'change-me'; set a real value first"
	exit 2
fi

# Backup secrets in .env reach every app container. Warn, keep deploying.
warn_legacy_backup_env notify

previous="$(cat .deployed-tag 2>/dev/null || true)"
ts="$(date -u +%Y%m%dT%H%M%SZ)"
snapshot="pre-${tag}-${ts}.tar.gz"
image="$(env_get STONKS_IMAGE)"
# The containers run as uid 10001; make sure it owns the data folder.
docker run --rm -v "$(dirname "$(data_path)"):/srv" "$ALPINE_IMAGE" \
	sh -c "mkdir -p /srv/$(basename "$(data_path)") && chown 10001:10001 /srv/$(basename "$(data_path)")"

log "deploying $image:$tag (previous: ${previous:-none})"
if ! data_ready || ! snapshot_room; then
	notify error "deploy of $tag refused: the data cannot be saved and put back safely, the log says why. Nothing was stopped"
	exit 1
fi

# 1. Pull first: a missing image fails before anything changes. The shell's
#    value wins over the tag in .env, which still names the running version.
if ! STONKS_IMAGE_TAG="$tag" compose pull; then
	notify error "deploy of $tag failed: its image could not be pulled; nothing was stopped"
	exit 1
fi

# 2. The build provenance, after the last pull: the tag could move between two
#    pulls, and only what was pulled last runs. Nothing is stopped before it
#    checks out.
if ! verify_provenance "$image:$tag"; then
	notify error "deploy of $tag refused: its image could not be pulled or its build provenance did not verify; nothing was stopped (REQ-OPS-CI-12)"
	exit 1
fi

# 3. Trading comes first: the running app drains, or the deploy is refused.
drain_app "deploy of $tag" "$override_reason" || exit 4

env_set STONKS_IMAGE_TAG "$tag"

snapshot_complete=0
rollback() {
	local reason="$1" restored=0 note=""
	trap - ERR
	notify error "deploy of $tag failed ($reason); rolling back to ${previous:-nothing}"
	# Before the data goes back, so what is started by hand after a crash in
	# here is not the version that failed.
	[ -z "$previous" ] || env_set STONKS_IMAGE_TAG "$previous"
	stop_writers || true
	# Without a complete snapshot nothing has touched the data yet.
	if [ "$snapshot_complete" = 1 ]; then
		note=". What $tag wrote is kept in the pre-restore folder of the data"
		snapshot_restore "$snapshot" "$previous" || restored=$?
	fi
	if [ "$restored" = 1 ]; then
		note=", on the data as $tag left it"
		notify error "the snapshot could not be put back, so the data stays as $tag left it, maybe with its newer schema"
	elif [ "$restored" != 0 ]; then
		notify error "nothing was started: the data folder is not whole, see docs/runbooks/deploy-failed.md"
		exit 1
	fi
	if [ -z "$previous" ]; then
		log "first deploy failed; nothing to roll back to"
		exit 1
	fi
	# set -e is still on: a failing `up` must not end the script before the
	# health check below reports the outcome.
	compose up -d --remove-orphans || log "compose up for $previous failed"
	if wait_healthy 180; then
		notify warning "rolled back to $previous after failed deploy of $tag$note"
	else
		notify error "rollback to $previous is NOT healthy; see docs/runbooks/deploy-failed.md"
	fi
	exit 1
}
trap 'rollback "command failed at line $LINENO"' ERR

# 4. Stop writers so the snapshot and migrations see a quiet lake.
stop_writers

# 5. Local snapshot for instant rollback, plus the off-server backup if set up.
snapshot_create "${snapshot%.tar.gz}"
snapshot_complete=1
if [ -n "$(backup_env_get RESTIC_REPOSITORY)" ]; then
	"$DEPLOY_DIR/backup/backup.sh" --services-stopped --tag "pre-deploy-$tag" ||
		notify warning "pre-deploy off-server backup failed; local snapshot $snapshot kept"
fi

# 6. Migrations (both stores). Idempotent.
compose run --rm --no-deps api stonks db init

# 7. Start the new version and check it.
compose up -d --remove-orphans
if ! wait_healthy 180; then
	rollback "health check timed out"
fi
trap - ERR

# A redeploy of the same tag keeps the recorded previous tag, so rollback.sh
# still goes back to an older version instead of to this one.
if [ "$previous" != "$tag" ]; then
	printf '%s\n' "$previous" >.previous-tag
fi
printf '%s\n' "$tag" >.deployed-tag
snapshot_prune 5

# Refresh the maintenance crontab (backups, restore test, host checks).
if command -v crontab >/dev/null 2>&1; then
	sed "s|@DEPLOY_DIR@|$DEPLOY_DIR|g" "$DEPLOY_DIR/crontab" | crontab -
fi

notify info "deployed $tag (previous: ${previous:-none})"
log "done"
