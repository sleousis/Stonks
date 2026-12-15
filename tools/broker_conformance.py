"""Run the broker conformance suite and record which adapters passed it
(REQ-LEAD-BRK-5).

    uv run python -m tools.broker_conformance

It runs ``tests/integration/brokers`` and, only when every case passed,
rewrites ``src/stonks/execution/brokers/conformance.json`` with a hash of
each adapter's source. A route whose adapter is missing there, or whose
source changed since, only reads (``conformance.route_gate``). Commit the
record with the adapter change.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime

SUITE = "tests/integration/brokers"


def main(argv: list[str] | None = None) -> int:
    del argv
    run = subprocess.run(
        [sys.executable, "-m", "pytest", SUITE, "-q", "-p", "no:cacheprovider",
         "--deselect", f"{SUITE}/test_broker_conformance.py::"
         "test_the_record_matches_the_installed_adapters"],
        check=False,
    )  # fmt: skip
    if run.returncode != 0:
        print("The suite failed: the record was left as it was.", file=sys.stderr)
        return 1
    from stonks.execution.brokers.conformance import RECORD_PATH, build_record
    from tests.fakes.broker_harnesses import harnesses

    record = build_record(harnesses(), datetime.now(UTC).date().isoformat())
    RECORD_PATH.write_text(record.to_json(), encoding="utf-8", newline="\n")
    print(f"Recorded {', '.join(sorted(record.adapters))} in {RECORD_PATH.name}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
