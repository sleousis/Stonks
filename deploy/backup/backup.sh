#!/usr/bin/env bash
# Nightly encrypted off-server backup with restic (Phase 14.5).
#
# What gets backed up:
#   1. The running api takes the backup itself (`python -m stonks.ops backup
#      --server`, POST /api/backups over loopback): it holds the lake, copies
#      it in one DuckDB transaction and the state DB through SQLite's online
#      backup, into /data/backups. restic uploads that folder. Nothing stops.
#      If that backup fails, this script fails (healthcheck ping /fail and a
#      notice). It never stops the writers instead: that could cut a tick or
#      the intraday engine short.
#   2. Only an image without the online backup (before stonks.ops.server_backup),
#      or a run with --services-stopped (restore-test, rollback), copies the
#      whole data volume with the writers (api, scheduler, lab-worker) stopped.
#      It starts them again only when it stopped them: after a deploy that was
#      cut short, the containers may be of the version that failed. While a
#      restore of the data folder is unfinished it copies nothing, half the
#      data is no backup, and says so every night.
#
# Usage: deploy/backup/backup.sh [--services-stopped] [--tag TAG]
# Needs RESTIC_REPOSITORY, RESTIC_PASSWORD and the bucket keys in
# deploy/backup.env (backup.env.example). The old layout, with them in
# deploy/.env, still works but warns: see migrate-backup-env.sh.
set -Eeuo pipefail

DEPLOY_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC2034 # read by log() in lib.sh
LOG_TAG=backup
# shellcheck source=../scripts/lib.sh
. "$DEPLOY_DIR/scripts/lib.sh"
cd "$DEPLOY_DIR"

services_stopped=0
tags=(--tag nightly)
while [ $# -gt 0 ]; do
	case "$1" in
	--services-stopped) services_stopped=1 ;;
	--tag)
		tags=(--tag "$2")
		shift
		;;
	*)
		log "unknown argument $1"
		exit 2
		;;
	esac
	shift
done

hc="$(backup_env_get HC_PING_BACKUP)"
[ -n "$(backup_env_get RESTIC_REPOSITORY)" ] || {
	log "RESTIC_REPOSITORY not set; skipping"
	exit 0
}
# The example file's old placeholder encrypts the off-server copy with a
# password anyone can guess. Warn on every run, but still back up: no copy
# at all is worse. To fix, add a new key and remove the old one:
#   restic key add, then restic key remove <old id>, then update backup.env.
if [ "$(backup_env_get RESTIC_PASSWORD)" = "change-me" ]; then
	notify warning "RESTIC_PASSWORD is the placeholder 'change-me'; change the repository key"
fi
warn_legacy_backup_env notify
ping_hc "$hc" start

restarted=0
finish() {
	local rc=$?
	if [ "$restarted" = 1 ]; then
		start_writers || notify error "backup could not restart the api and the other writers"
	fi
	if [ "$rc" = 0 ]; then
		ping_hc "$hc"
	else
		ping_hc "$hc" fail
		notify error "off-server backup failed (exit $rc)"
	fi
}
trap finish EXIT

whole=1
data_whole || {
	whole=0
	notify error "the data folder is missing or a restore of it is unfinished. Nothing is copied from it or started on it. See docs/runbooks/deploy-failed.md, section 5"
}

restic() { restic_run "$@"; }

# Create the repository on first use.
if ! restic cat config >/dev/null 2>&1; then
	log "initialising restic repository"
	restic init
fi

# The api holds the lake, so a second process in its container cannot copy
# it: ask the server to take the backup (loopback, with STONKS_CLI_TOKEN from
# .env, or the shared STONKS_API_TOKEN while it still works).
backup_cmd="$(env_get STONKS_BACKUP_CMD "python -m stonks.ops backup --server http://127.0.0.1:8000")"
app_backup=0
if [ "$services_stopped" = 0 ] &&
	compose exec -T api python -c "import stonks.ops.server_backup" >/dev/null 2>&1; then
	log "app backup: $backup_cmd"
	# shellcheck disable=SC2086 # the command is meant to word-split
	if compose exec -T api $backup_cmd; then
		app_backup=1
	else
		log "the api could not take the backup; the writers keep running, no upload tonight"
		exit 1
	fi
fi

if [ "$app_backup" = 1 ]; then
	restic backup "${tags[@]}" --host stonks --exclude /data/backups/offsite/work /data/backups
else
	[ "$whole" = 1 ] || exit 1
	if [ "$services_stopped" = 0 ] && ! writers_stopped; then
		stop_writers
		restarted=1
	fi
	restic backup "${tags[@]}" --host stonks --exclude /data/backups /data
fi

# Retention: 7 daily, 4 weekly, 12 monthly.
restic forget --host stonks --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune
log "done"
