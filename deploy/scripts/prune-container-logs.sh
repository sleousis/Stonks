#!/usr/bin/env bash
# Remove container log lines older than 90 days (REQ-QUAL-PRIV-5). Docker
# rotates its json-file logs by size only, so a quiet container could keep a
# line for years. Runs as root once a day: deploy/pc/systemd on the home PC,
# cron on a cloud server.
#
# Docker keeps the newest file open and may write at a fixed offset, so that
# file is never cut or replaced. Its old lines are overwritten with spaces,
# which every reader of the log skips. A rotated file whose last write is
# older than the limit is deleted.
#
# Usage: prune-container-logs.sh [--dry-run]
#   STONKS_LOG_DAYS        days kept (default 90, 1 to 90)
#   COMPOSE_PROJECT_NAME   the Compose project (default stonks)
set -Eeuo pipefail
export LC_ALL=C

days="${STONKS_LOG_DAYS:-90}"
project="${COMPOSE_PROJECT_NAME:-stonks}"
dry=""
[ "${1:-}" = "--dry-run" ] && dry=1
if ! [[ "$days" =~ ^[0-9]+$ ]] || [ "$days" -lt 1 ] || [ "$days" -gt 90 ]; then
	echo "STONKS_LOG_DAYS must be 1 to 90, not $days" >&2
	exit 2
fi
cutoff="$(date -u -d "$days days ago" +%Y-%m-%dT%H:%M:%S)"

# The bytes of the first lines that are older than the cutoff. Lines blanked
# by an earlier run count too, but only when a new old line follows them.
old_bytes() {
	awk -v cutoff="$cutoff" '
		{ total += length($0) + 1 }
		/^ *$/ { next }
		match($0, /"time":"[0-9T:-]+[.0-9]*Z"}$/) {
			if (substr($0, RSTART + 8, 19) >= cutoff) exit
			old = total
			next
		}
		{ exit }
		END { printf "%d", old }
	' "$1"
}

blank_old_lines() {
	local file="$1" bytes
	# One descriptor for the whole step: a rotation renames the file, and
	# the new one must not be touched.
	exec 3<>"$file"
	bytes="$(old_bytes /dev/fd/3)"
	if [ "${bytes:-0}" -gt 0 ]; then
		echo "$file: $bytes bytes of lines older than $days days"
		if [ -z "$dry" ]; then
			head -c "$bytes" /dev/fd/3 | tr -c '\n' ' ' |
				dd of=/dev/fd/3 bs=64k conv=notrunc iflag=fullblock status=none
		fi
	fi
	exec 3>&-
}

ids="$(docker ps -aq --filter "label=com.docker.compose.project=$project")"
for id in $ids; do
	log="$(docker inspect --format '{{.LogPath}}' "$id")"
	if [ -z "$log" ] || [ ! -f "$log" ]; then
		continue
	fi
	for old in "$log".*; do
		[ -f "$old" ] || continue
		if [ -n "$(find "$old" -maxdepth 0 ! -newermt "$cutoff UTC")" ]; then
			echo "$old: last written more than $days days ago"
			[ -n "$dry" ] || rm -f -- "$old"
		elif [ "${old%.gz}" = "$old" ]; then
			blank_old_lines "$old"
		fi
	done
	blank_old_lines "$log"
done
