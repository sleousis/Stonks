#!/usr/bin/env bash
# One-command rollback to the previously deployed tag (Phase 14.4).
#
# Usage:
#   deploy/scripts/rollback.sh               # previous tag, keep data as is
#   deploy/scripts/rollback.sh --with-data   # also restore the snapshot taken
#                                            # before the current tag was deployed
#   deploy/scripts/rollback.sh v1.2.2        # a specific tag
#   ... --override "the app hangs"           # past the trading guard
#
# Like deploy.sh it refuses (exit 4) while the running app has approved
# tickets in their submit window, a trading run due or the intraday engine
# running, or does not answer (REQ-OPS-DEP-17). An api that does not run at
# all needs no override.
#
# --with-data goes on without everything written since that deploy (ticks,
# orders, ingests), which stays in pre-restore-<time> in the data folder. Use
# it only when the newer version's migrations broke the old one. Everybody signs
# in again, and portfolios at a broker stay halted until a reconcile passes.
set -Eeuo pipefail

DEPLOY_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC2034 # read by log() in lib.sh
LOG_TAG=rollback
# shellcheck source=lib.sh
. "$DEPLOY_DIR/scripts/lib.sh"
cd "$DEPLOY_DIR"

with_data=0
target=""
override_reason=""
while [ $# -gt 0 ]; do
	case "$1" in
	--with-data) with_data=1 ;;
	-h | --help)
		sed -n '2,20p' "$0"
		exit 0
		;;
	--override)
		read_override "$@" || exit 2
		shift
		;;
	-*)
		log "unknown argument $1"
		exit 2
		;;
	*) target="$1" ;;
	esac
	shift
done

current="$(cat .deployed-tag 2>/dev/null || true)"
[ -n "$target" ] || target="$(cat .previous-tag 2>/dev/null || true)"
[ -n "$target" ] || {
	log "no previous tag recorded; pass one: rollback.sh v1.2.3"
	exit 2
}

# The older image is checked like a new one before it runs (REQ-OPS-CI-12).
if ! verify_provenance "$(env_get STONKS_IMAGE):$target"; then
	notify error "rollback to $target refused: its image could not be pulled or its build provenance did not verify; nothing was stopped"
	exit 1
fi
log "rolling back ${current:-unknown} -> $target"
# Everything that can say no comes before the app is stopped.
data_ready || exit 1
if [ "$with_data" = 1 ]; then
	snap="$(find "$(snapshot_dir)" -maxdepth 1 -name "pre-${current}-*.tar.gz" -printf '%f\n' 2>/dev/null | sort | tail -n 1)"
	[ -n "$snap" ] || {
		log "no pre-deploy snapshot for $current, nothing was stopped"
		exit 1
	}
	snapshot_room || exit 1
	can_secure "$target" || {
		log "$target cannot make restored data safe to start on, nothing was stopped. Pick a newer tag, or go back without --with-data"
		exit 1
	}
fi
drain_app "rollback to $target" "$override_reason" || exit 4
ran=1
! writers_stopped || ran=0
stop_writers

# The data is what it was, so the version that ran goes on. When none ran, the
# containers may be of a version whose deploy failed.
give_up() {
	if [ "$ran" = 0 ]; then
		notify error "rollback to $target stopped: $1. The data is as it was. The app did not run before, so nothing was started"
		exit 1
	fi
	notify error "rollback to $target stopped: $1. ${current:-the current version} is started again on the data as it was"
	start_writers || log "it did not start, run: docker compose up -d"
	exit 1
}

if [ "$with_data" = 1 ]; then
	# Keep what we are about to overwrite, just in case.
	snapshot_create "before-rollback-$(date -u +%Y%m%dT%H%M%SZ)" || give_up "the safety copy of the data failed"
	restored=0
	snapshot_restore "$snap" "$target" || restored=$?
	if [ "$restored" = 1 ]; then
		give_up "the snapshot could not be put back"
	elif [ "$restored" != 0 ]; then
		notify error "rollback to $target stopped and nothing was started: the data folder is not whole, see docs/runbooks/deploy-failed.md"
		exit 1
	fi
fi

env_set STONKS_IMAGE_TAG "$target"
compose up -d --remove-orphans
if wait_healthy 180; then
	printf '%s\n' "$current" >.previous-tag
	printf '%s\n' "$target" >.deployed-tag
	notify warning "manual rollback ${current:-unknown} -> $target done"
else
	notify error "rollback to $target is NOT healthy; see docs/runbooks/deploy-failed.md"
	exit 1
fi
