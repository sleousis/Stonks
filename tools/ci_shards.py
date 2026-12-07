"""Split the test suite into CI shards.

CI runs pytest in several parallel jobs. Each job asks this tool for its
share of the test modules. The split is by file and deterministic: the
slowest files go first, each to the shard with the least seconds so far
(longest processing time first). Every test module lands in exactly one
shard.

Seconds come from ``tools/test_durations.json``, measured in CI and
refreshed with ``python -m tools.ci_durations refresh``. A file missing from
it (a new test module) is estimated from its size, scaled by the median
seconds per byte of the files that are measured. With no measurements at
all, size alone is the weight.

The browser journeys under ``tests/e2e`` are opt in (``-m e2e``): the Python
shards only collect and skip them, so they weigh nothing there. They weigh
their measured seconds when the folder split is ``tests/e2e`` itself.

    uv run python -m tools.ci_shards 1 6             # shard 1 of 6 of tests/
    uv run python -m tools.ci_shards 2 4 tests/e2e   # shard 2 of 4 of the e2e journeys
    uv run python -m tools.ci_shards 1 2 --only selected.json   # a pull request's selection
"""

from __future__ import annotations

import json
import statistics
import sys
from collections.abc import Collection
from pathlib import Path

#: The module names pytest collects by default (``python_files``).
PATTERNS = ("test_*.py", "*_test.py")

#: Measured seconds per test module, relative to the repo root.
DURATIONS_FILE = Path("tools") / "test_durations.json"

#: Test folders that run only when asked for by marker. They weigh nothing
#: in a split of a folder above them.
OPT_IN_DIRS = ("tests/e2e",)


def find_test_files(tests: Path, root: Path) -> list[str]:
    """Every test module under ``tests``, as sorted POSIX paths from ``root``."""
    found = {path for pattern in PATTERNS for path in tests.rglob(pattern) if path.is_file()}
    return sorted(path.relative_to(root).as_posix() for path in found)


def load_durations(root: Path) -> dict[str, float]:
    """The committed seconds per test module, or ``{}`` when there is no file."""
    path = root / DURATIONS_FILE
    if not path.is_file():
        return {}
    return {str(k): float(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}


def _opt_in_skipped(name: str, split: str | None) -> bool:
    for folder in OPT_IN_DIRS:
        inside = name.startswith(folder + "/")
        split_inside = split is not None and (split == folder or split.startswith(folder + "/"))
        if inside and not split_inside:
            return True
    return False


def weights(
    names: list[str],
    root: Path,
    durations: dict[str, float],
    tests: Path | None = None,
) -> dict[str, float]:
    """Expected seconds for each of ``names``.

    ``tests`` is the folder being split (default ``root / "tests"``); files
    in an opt-in folder above it weigh 0.
    """
    folder = (tests if tests is not None else root / "tests").resolve()
    try:
        split: str | None = folder.relative_to(root.resolve()).as_posix()
    except ValueError:
        split = None
    sizes = {name: (root / name).stat().st_size for name in names}
    ratios = [durations[n] / sizes[n] for n in names if n in durations and sizes[n] > 0]
    per_byte = statistics.median(ratios) if ratios else 1.0
    out: dict[str, float] = {}
    for name in names:
        if _opt_in_skipped(name, split):
            out[name] = 0.0
        elif name in durations:
            out[name] = float(durations[name])
        else:
            out[name] = sizes[name] * per_byte
    return out


def shard(
    tests: Path,
    root: Path,
    index: int,
    total: int,
    durations: dict[str, float] | None = None,
    only: Collection[str] | None = None,
) -> list[str]:
    """The test modules of shard ``index`` (1-based) out of ``total``.

    ``durations`` defaults to ``tools/test_durations.json`` under ``root``.
    ``only`` limits the split to those modules (a pull request's selection
    from ``tools/affected_tests.py``).
    """
    if total < 1 or not 1 <= index <= total:
        raise ValueError(f"shard {index} of {total} is out of range")
    if durations is None:
        durations = load_durations(root)
    cost = weights(find_test_files(tests, root), root, durations, tests=tests)
    if only is not None:
        keep = set(only)
        cost = {name: c for name, c in cost.items() if name in keep}
    loads = [0.0] * total
    shards: list[list[str]] = [[] for _ in range(total)]
    for name in sorted(cost, key=lambda n: (-cost[n], n)):
        target = loads.index(min(loads))
        shards[target].append(name)
        loads[target] += cost[name]
    return sorted(shards[index - 1])


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        only: list[str] | None = None
        if "--only" in args:
            at = args.index("--only")
            if at + 1 >= len(args):
                raise ValueError("--only needs a file")
            only = [str(n) for n in json.loads(Path(args[at + 1]).read_text(encoding="utf-8"))]
            del args[at : at + 2]
        if len(args) not in (2, 3):
            raise ValueError("expected INDEX TOTAL [TESTS_DIR]")
        index, total = int(args[0]), int(args[1])
        tests = Path(args[2] if len(args) == 3 else "tests")
        if not tests.is_dir():
            raise ValueError(f"{tests} is not a folder")
        files = shard(tests, Path("."), index, total, only=only)
    except (ValueError, OSError) as exc:
        print(
            f"usage: python -m tools.ci_shards INDEX TOTAL [TESTS_DIR] [--only FILE.json] ({exc})",
            file=sys.stderr,
        )
        return 2
    print("\n".join(files))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
