#!/bin/sh
# Snapshots and restores of the data folder, inside the helper container.
# lib.sh runs it (data_tool), not a person:
#
#   data-folder.sh DATA SNAPSHOTS room              print the KB needed and the KB free
#   data-folder.sh DATA SNAPSHOTS snapshot NAME     write NAME.tar.gz, complete or not at all
#   data-folder.sh DATA SNAPSHOTS unpack FILE       unpack a snapshot next to the data and print
#                                                   "state" when it holds a state DB, else "no-state"
#   data-folder.sh DATA SNAPSHOTS swap TIME         replace the data with what was unpacked
#   data-folder.sh DATA SNAPSHOTS whole             fail when a restore was cut short
#   data-folder.sh DATA SNAPSHOTS settle [TIME]     clear up a restore that was cut short and
#                                                   print how it ended: "finished" (the snapshot
#                                                   is in place), "undone" (the old data is back)
#                                                   or "unclear" (one of the two)
#
# A restore is an unpack and a swap. In between, lib.sh makes the unpacked state
# DB safe to start on. It never deletes data. It unpacks into
# DATA/.restore/unpacking, renames that to DATA/.restore/new, renames the old
# files into DATA/.restore/old, renames that folder to DATA/pre-restore-TIME,
# then renames the new files into place. DATA itself
# stays the same folder, because the Compose volume is bound to it. backups/
# and earlier pre-restore-* folders stay where they are.
#
# A crash can stop it anywhere. What is left in DATA/.restore says how far it
# came, so `settle` knows what to do:
#   old/ is there       the old data was not all moved: put it back
#   only new/ is there  the old data is safe aside: finish moving the new data in
#   neither             it had not begun, or only this folder was left to remove
#
# SQLite and DuckDB replay a write-ahead log over whatever store lies beside
# it, so a store and its side files (-wal, -shm, -journal, .wal) must stay
# together. They leave DATA before their store and come back after it. A side
# file in DATA without its store is therefore never ours: somebody started the
# app after the crash, and a person has to look (docs/runbooks/deploy-failed.md).
set -eu

data="$1" snapshots="$2" action="$3"
shift 3
work="$data/.restore"

there() { [ -e "$1" ] || [ -L "$1" ]; }

# is_side NAME: does the file belong to the store beside it? Sets store.
is_side() {
	case "$1" in
	*-wal | *-shm | *-journal) store="${1%-*}" ;;
	*.wal) store="${1%.wal}" ;;
	*) return 1 ;;
	esac
}

# each FOLDER COMMAND...: run COMMAND... NAME for every entry a restore moves.
each() {
	folder="$1"
	shift
	for entry in "$folder"/* "$folder"/.[!.]* "$folder"/..?*; do
		there "$entry" || continue
		case "${entry##*/}" in
		backups | .restore | pre-restore-*) ;;
		*) "$@" "${entry##*/}" || return 1 ;;
		esac
	done
}

# find_clash FROM TO NAME: say what keeps NAME out of TO, and set clash.
find_clash() {
	for name in "$3" "$3-wal" "$3-shm" "$3-journal" "$3.wal"; do
		there "$2/$name" || continue
		# A side file that is on both sides is named when its own turn comes.
		[ "$name" = "$3" ] || ! there "$1/$name" || continue
		clash=1
		echo "in the way in the data folder: $name" >&2
	done
	is_side "$3" && there "$2/$store" && ! there "$1/$store" || return 0
	# The store of this side file went first. Ours was last written before the
	# restore began.
	if [ ! -e "$work/began" ] || [ -n "$(find "$2/$store" -prune -newer "$work/began")" ]; then
		clash=1
		echo "$store in the data folder was used without ${1#"$data/"}/$3, they no longer belong together" >&2
	fi
}

# move KIND FROM TO NAME: rename NAME if it is of that KIND.
move() {
	if is_side "$4"; then kind=side; else kind=store; fi
	[ "$kind" != "$1" ] || mv "$2/$4" "$3/"
}

# move_all FROM TO: rename everything in FROM into TO, or nothing at all when
# that would overwrite a file or put a store beside the log of another one.
move_all() {
	clash=0
	each "$1" find_clash "$1" "$2"
	[ "$clash" = 0 ] || return 1
	if [ "$1" = "$data" ]; then
		each "$1" move side "$1" "$2" && each "$1" move store "$1" "$2"
	else
		each "$1" move store "$1" "$2" && each "$1" move side "$1" "$2"
	fi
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
unpack)
	# The folder comes first: from here on, a crash shows.
	mkdir "$work"
	: >"$work/began"
	mkdir "$work/old" "$work/unpacking"
	gunzip -c <"$snapshots/$1" >/dev/null
	tar xzf "$snapshots/$1" -C "$work/unpacking"
	sync
	if [ -f "$work/unpacking/state.sqlite" ]; then echo state; else echo no-state; fi
	;;
swap)
	# The live state DB was read since the unpack, which can fold its log into it.
	: >"$work/began"
	sync
	mv "$work/unpacking" "$work/new"
	move_all "$data" "$work/old"
	mv "$work/old" "$data/pre-restore-$1"
	move_all "$work/new" "$data"
	rmdir "$work/new"
	rm "$work/began"
	rmdir "$work"
	;;
whole)
	if there "$work"; then exit 1; fi
	;;
settle)
	left=unclear
	if [ -d "$work/old" ]; then
		move_all "$work/old" "$data"
		# old/ goes last: without it, what is left of new/ would count as data.
		rm -rf "$work/new" "$work/unpacking"
		rmdir "$work/old"
		left=undone
	elif [ -d "$work/new" ]; then
		move_all "$work/new" "$data"
		rmdir "$work/new"
		left=finished
	fi
	if [ -d "$work" ]; then
		rm -f "$work/began"
		rmdir "$work"
	fi
	[ ! -d "$data/pre-restore-${1:-none}" ] || left=finished
	echo "$left"
	;;
*)
	echo "unknown action $action" >&2
	exit 2
	;;
esac
