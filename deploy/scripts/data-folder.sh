#!/bin/sh
# Snapshots and restores of the data folder, inside the helper container.
# lib.sh runs it (data_tool), not a person:
#
#   data-folder.sh DATA SNAPSHOTS room              print the KB needed and the KB free
#   data-folder.sh DATA SNAPSHOTS snapshot NAME     write NAME.tar.gz, complete or not at all
#   data-folder.sh DATA SNAPSHOTS restore FILE TIME replace the data with a snapshot
#   data-folder.sh DATA SNAPSHOTS settle [TIME]     clear up a restore that was cut short,
#                                                   print "finished" if the one of TIME is in place
#
# A restore never deletes data. It unpacks into DATA/.restore/new, renames the
# old files into DATA/.restore/old, renames that folder to
# DATA/pre-restore-TIME, then renames the new files into place. DATA itself
# stays the same folder, because the Compose volume is bound to it. backups/
# and earlier pre-restore-* folders stay where they are.
#
# A crash can stop it anywhere. What is left in DATA/.restore says how far it
# came, so `settle` knows what to do:
#   old/ is there       the old data was not all moved: put it back
#   only new/ is there  the old data is safe aside: finish moving the new data in
#   neither             nothing was changed yet
set -eu

data="$1" snapshots="$2" action="$3"
shift 3
work="$data/.restore"

# move_all FROM TO: rename everything in FROM into TO. Never overwrites.
move_all() {
	for entry in "$1"/* "$1"/.[!.]* "$1"/..?*; do
		[ -e "$entry" ] || [ -L "$entry" ] || continue
		name="${entry##*/}"
		case "$name" in
		backups | .restore | pre-restore-*) continue ;;
		esac
		if [ -e "$2/$name" ] || [ -L "$2/$name" ]; then
			echo "$name is both in $1 and in $2, so nothing is overwritten" >&2
			return 1
		fi
		mv "$entry" "$2/" || return 1
	done
}

case "$action" in
room)
	# What a tar of the data can take, twice: the snapshot, and unpacking it
	# next to the data when it has to go back. A file with several names (lab
	# snapshots share the bar files) counts once, as in the tar.
	needed="$(
		cd "$data" &&
			find . \( -path ./backups -o -path './pre-restore-*' \) -prune -o \
				-type f -exec stat -c '%d:%i %s' {} + |
			awk '!seen[$1]++ { bytes += $2 + 1024 } END { printf "%.0f", 2 * bytes / 1024 }'
	)"
	echo "$needed $(df -Pk "$snapshots" | awk 'NR == 2 { print $4 }')"
	;;
snapshot)
	partial="$snapshots/$1.tar.gz.partial"
	rm -f "$snapshots"/*.tar.gz.partial # cut short by a crash
	# The final name means complete: tar was happy and the archive reads back.
	if ! tar czf "$partial" --exclude=./backups --exclude='./pre-restore-*' -C "$data" . ||
		! gunzip -c <"$partial" >/dev/null; then
		rm -f "$partial"
		exit 1
	fi
	sync
	mv "$partial" "$snapshots/$1.tar.gz"
	;;
restore)
	gunzip -c <"$snapshots/$1" >/dev/null
	mkdir "$work" "$work/old" "$work/unpacking"
	tar xzf "$snapshots/$1" -C "$work/unpacking"
	sync
	mv "$work/unpacking" "$work/new"
	move_all "$data" "$work/old"
	mv "$work/old" "$data/pre-restore-$2"
	move_all "$work/new" "$data"
	rmdir "$work/new" "$work"
	;;
settle)
	[ ! -d "$work" ] || echo "clearing up a restore that was cut short" >&2
	if [ -d "$work/old" ]; then
		move_all "$work/old" "$data"
		# old/ goes last: without it, what is left of new/ would count as data.
		rm -rf "$work/new" "$work/unpacking"
		rmdir "$work/old"
	elif [ -d "$work/new" ]; then
		move_all "$work/new" "$data"
		rmdir "$work/new"
	fi
	[ ! -d "$work" ] || rmdir "$work"
	[ ! -d "$data/pre-restore-${1:-none}" ] || echo finished
	;;
*)
	echo "unknown action $action" >&2
	exit 2
	;;
esac
