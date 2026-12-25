"""``uv run python -m tools.engine_bench``: see the package doc."""

from __future__ import annotations

import sys

from tools.engine_bench.cli import main

if __name__ == "__main__":
    sys.exit(main())
