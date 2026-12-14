"""Bring a folder of hard links in line with a Parquet bar store
(REQ-OPS-CD-18, REQ-OPS-BAK-25).

A store holds millions of partition files, one folder per year of each
series, so linking them one by one takes most of an hour. Most of them
never change: writers replace a partition (``os.replace``), they never edit
one, so a link made last week still is the live file unless the series was
written since. :func:`mirror_partitions` therefore lists both sides and
links only what differs. On an empty target that is every file. On the
bars of an older backup it is the few series written since.

What the target holds afterwards is the same either way:

- A file counts as unchanged when its size and its modification time (and
  its inode where the folder listing gives one) match the live file. The
  links of one file share them, and a partition written again gets a new
  time. A copy on another disk never matches and is copied again.
- A series that differs is listed and linked again under its writer lock, so
  it comes from one moment. A series that does not differ needs no lock: the
  target already holds it as of one moment, and a write that lands between
  the two listings either shows as a difference or is wholly after them.
- Whatever the live store does not have is removed from the target.

Series are handled on several threads, but reported in path order, so the
caller can write an index while the links are made.
"""

from __future__ import annotations

import os
import shutil
import threading
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from stonks.store.bars import _SENTINEL, ParquetBarStore, _encode, _partition_of

#: Series one thread handles per task.
_CHUNK = 32
#: The sentinel's interval folder, which every store has.
_SENTINEL_DIR = f"interval={_encode(_SENTINEL[0])}"

#: ``year=2024/part-0.parquet`` to size, modification time and inode.
_Listing = dict[str, tuple[int, int, int]]
#: Path of one file under the store's root, and its size.
BarFile = tuple[str, int]


@dataclass(frozen=True)
class MirrorResult:
    #: Series folders the target holds now.
    series: int
    files: int
    bytes: int
    #: Series that were linked anew, in whole or in part.
    changed: int


@dataclass(frozen=True)
class _Series:
    #: ``interval=1d/ticker=AAPL.US``.
    rel: str
    files: list[BarFile]
    changed: bool


def mirror_partitions(
    store: ParquetBarStore,
    target_root: str | Path,
    *,
    on_files: Callable[[list[BarFile]], None] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    workers: int = 1,
) -> MirrorResult:
    """Make ``target_root`` hold exactly the partition files of ``store``,
    reusing the links it already has (see the module doc).

    ``on_files`` gets the files of each series, in path order. ``on_progress
    (done, total)`` counts series and may raise to stop. A stopped run
    leaves a target the next one continues from."""
    target = Path(target_root)
    target.mkdir(parents=True, exist_ok=True)
    work = _plan(store, target)
    done = files = size = changed = series = 0
    if on_progress is not None:
        on_progress(0, len(work))
    for batch in _run(store, target, work, max(1, workers)):
        for item in batch:
            done += 1
            changed += item.changed
            if not item.files:
                continue
            series += 1
            files += len(item.files)
            size += sum(n for _, n in item.files)
            if on_files is not None:
                on_files(item.files)
        if on_progress is not None:
            on_progress(done, len(work))
    return MirrorResult(series=series, files=files, bytes=size, changed=changed)


def _plan(store: ParquetBarStore, target: Path) -> list[tuple[str, bool]]:
    """``(series folder, is it in the target)`` in path order. Removes the
    intervals and series the store no longer has, before anything is linked:
    a ticker renamed only by case would otherwise meet its old folder."""
    live = _folders(store.root, "interval=")
    if _SENTINEL_DIR not in live:
        # No bar was ever written: an empty copy still needs its sentinel.
        ParquetBarStore(target, store._con).ensure_layout()
    for entry in list(os.scandir(target)):
        if entry.name not in live and entry.name != _SENTINEL_DIR:
            _remove(entry.path)
    work: list[tuple[str, bool]] = []
    for interval in sorted(live | {_SENTINEL_DIR}):
        source = store.root if interval in live else target
        wanted = _folders(source / interval, "ticker=")
        have: set[str] = set()
        if (target / interval).is_dir():
            for entry in list(os.scandir(target / interval)):
                if entry.name in wanted and entry.is_dir(follow_symlinks=False):
                    have.add(entry.name)
                else:
                    _remove(entry.path)
        work.extend((f"{interval}/{name}", name in have) for name in sorted(wanted))
    return work


def _run(
    store: ParquetBarStore, target: Path, work: list[tuple[str, bool]], workers: int
) -> Iterator[list[_Series]]:
    """The series of ``work`` in order, a bounded window of them in flight."""
    stop = threading.Event()
    chunks = iter([work[i : i + _CHUNK] for i in range(0, len(work), _CHUNK)])

    def handle(chunk: list[tuple[str, bool]]) -> list[_Series]:
        out = []
        for rel, present in chunk:
            if stop.is_set():
                break
            out.append(_mirror_series(store, target, rel, present))
        return out

    pending: deque[Future[list[_Series]]] = deque()
    with ThreadPoolExecutor(workers, thread_name_prefix="bars-mirror") as pool:
        try:
            while True:
                while len(pending) < workers * 4:
                    chunk = next(chunks, None)
                    if chunk is None:
                        break
                    pending.append(pool.submit(handle, chunk))
                if not pending:
                    return
                yield pending.popleft().result()
        finally:
            stop.set()
            for future in pending:
                future.cancel()


def _mirror_series(store: ParquetBarStore, target: Path, rel: str, present: bool) -> _Series:
    source, dest = store.root / rel, target / rel
    if rel.startswith(_SENTINEL_DIR) and not source.is_dir():
        return _Series(rel, _files(rel, _listing(dest)), changed=False)  # _plan wrote it
    live = _listing(source)
    have: _Listing | None
    try:
        have = _listing(dest, strict=True) if present else {}
    except _NotPartitions:
        have = None
    if have == live and (live or not present):
        return _Series(rel, _files(rel, live), changed=False)
    interval, ticker, _ = _partition_of(source / "year=0" / "x")
    with store._series_lock(interval, ticker, required=False):
        live = _listing(source)
        if have is None:  # something that is no partition: start this one over
            _remove(str(dest))
            have = {}
        for name, facts in have.items():
            if live.get(name) != facts:
                store._retry_io((dest / name).unlink)
        made: set[str] = set()
        for name, facts in live.items():
            if have.get(name) == facts:
                continue
            year = name.split("/", 1)[0]
            if year not in made:
                _make_folder(f"{dest}/{year}")
                made.add(year)
            _link_or_copy(f"{source}/{name}", f"{dest}/{name}")
        for year in {n.split("/", 1)[0] for n in have} - {n.split("/", 1)[0] for n in live}:
            os.rmdir(dest / year)
        if not live and dest.is_dir():
            os.rmdir(dest)
    return _Series(rel, _files(rel, live), changed=True)


class _NotPartitions(Exception):
    """A target folder holds something that is no partition file."""


def _listing(series: Path, *, strict: bool = False) -> _Listing:
    """The partition files of one series folder, sorted. The folder listing
    carries size and time on Windows, so no file is opened. ``strict`` (the
    target) raises on anything else in there, which the store ignores."""
    out: _Listing = {}
    try:
        with os.scandir(series) as entries:
            years = sorted(entries, key=lambda e: e.name)
    except (FileNotFoundError, NotADirectoryError):
        return out
    for year in years:
        if not (year.name.startswith("year=") and year.is_dir(follow_symlinks=not strict)):
            if strict:
                raise _NotPartitions(year.path)
            continue
        try:
            with os.scandir(year.path) as entries:
                files = sorted(entries, key=lambda e: e.name)
        except FileNotFoundError:
            continue
        for file in files:
            if not file.name.endswith(".parquet"):
                if strict:
                    raise _NotPartitions(file.path)
                continue
            try:
                stat = file.stat()
            except FileNotFoundError:  # replaced since the listing: seen again under the lock
                continue
            out[f"{year.name}/{file.name}"] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
        if strict and not files:
            raise _NotPartitions(year.path)
    return out


def _folders(root: Path, prefix: str) -> set[str]:
    try:
        with os.scandir(root) as entries:
            return {e.name for e in entries if e.name.startswith(prefix) and e.is_dir()}
    except (FileNotFoundError, NotADirectoryError):
        return set()


def _make_folder(path: str) -> None:
    """``path``, made directly in the usual case: its parent exists."""
    try:
        os.mkdir(path)
    except FileExistsError:
        pass
    except FileNotFoundError:
        os.makedirs(path, exist_ok=True)


def _link_or_copy(src: str, dst: str) -> None:
    """Hard-link ``src`` at the new path ``dst``, or copy it where links are
    not possible."""
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _remove(path: str) -> None:
    """Remove a file or a folder of links. A link to a folder is removed
    itself, never followed."""
    if os.path.isdir(path) and not os.path.islink(path) and not os.path.isjunction(path):
        shutil.rmtree(path)
        return
    try:
        os.unlink(path)
    except PermissionError:
        os.rmdir(path)  # a junction on Windows


def _files(rel: str, listing: _Listing) -> list[BarFile]:
    return [(f"{rel}/{name}", facts[0]) for name, facts in listing.items()]
