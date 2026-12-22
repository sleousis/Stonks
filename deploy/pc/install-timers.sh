#!/usr/bin/env bash
# Install the nightly backup, the monthly restore test and the daily log
# pruning as systemd timers in the WSL distro "stonks" (cron is not running
# in WSL by default).
#
# Usage, from Windows (root inside the distro, no Windows admin prompt):
#   wsl -d stonks -u root -- /opt/stonks/deploy/pc/install-timers.sh <user>
# <user> is the distro user in the docker group that owns the checkout.
set -Eeuo pipefail

user="${1:-}"
if [ -z "$user" ]; then
	echo "usage: $0 <user in the docker group>" >&2
	exit 2
fi
id "$user" >/dev/null
DEPLOY_DIR="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_DIR="${STONKS_UNIT_DIR:-/etc/systemd/system}"

for unit in "$DEPLOY_DIR"/pc/systemd/*.service "$DEPLOY_DIR"/pc/systemd/*.timer; do
	sed -e "s|@DEPLOY_DIR@|$DEPLOY_DIR|g" -e "s|@USER@|$user|g" "$unit" >"$UNIT_DIR/$(basename "$unit")"
done

if [ -z "${STONKS_UNIT_DIR:-}" ]; then
	systemctl daemon-reload
	systemctl enable --now stonks-backup.timer stonks-restore-test.timer stonks-log-prune.timer
	systemctl list-timers 'stonks-*' --no-pager
fi
