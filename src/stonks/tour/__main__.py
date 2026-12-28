"""``python -m stonks.tour build --out DIR``: write the sample tour as static
files. It only writes files. It never uploads or publishes them."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from stonks.tour.build import build_tour


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m stonks.tour")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="Write the sample tour into an empty folder")
    build.add_argument("--out", type=Path, required=True, help="A new or empty folder")
    build.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date(2026, 12, 18),
        help="The sample day (default 2026-12-18, so builds repeat)",
    )
    args = parser.parse_args(argv)
    try:
        files = build_tour(args.out, as_of=args.as_of)
    except FileExistsError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"wrote {len(files)} files to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
