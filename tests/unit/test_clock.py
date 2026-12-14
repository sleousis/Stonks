"""The clock seam (roadmap 19.1)."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from stonks.core.clock import SYSTEM_CLOCK, Clock, FakeClock, iso_now, today


def test_system_clock_is_utc_and_a_clock():
    assert isinstance(SYSTEM_CLOCK, Clock)
    assert SYSTEM_CLOCK.now().tzinfo is UTC


def test_fake_clock_moves_only_when_told():
    clock = FakeClock(datetime(2026, 9, 28, 13, 0))  # naive means UTC
    assert clock.now() == datetime(2026, 9, 28, 13, 0, tzinfo=UTC)
    assert clock.now() == clock.now()
    clock.advance(timedelta(days=1, minutes=5))
    assert clock.now() == datetime(2026, 9, 29, 13, 5, tzinfo=UTC)
    clock.set(datetime(2026, 10, 1, tzinfo=UTC))
    assert today(clock) == date(2026, 10, 1)
    assert iso_now(clock) == "2026-10-01T00:00:00+00:00"


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "call",
    [
        "datetime.datetime.now()",
        "datetime.datetime.today()",
        "datetime.datetime.utcnow()",
        "datetime.datetime.fromtimestamp(0)",
        "datetime.date.today()",
        "datetime.date.fromtimestamp(0)",
    ],
)
@pytest.mark.parametrize("file", ["src/stonks/universes/refresh.py", "tools/x.py", "tests/x.py"])
def test_the_lint_refuses_a_local_now(call, file):
    """REQ-QUAL-I18N-5: no code asks for the naive local time."""
    done = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--stdin-filename", file, "-"],
        input=f"import datetime\n\nx = {call}\n",
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1, done.stderr
    assert "DTZ" in done.stdout


def test_no_file_is_excused_from_the_naive_time_rules():
    lint = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"][
        "lint"
    ]
    assert "DTZ" in lint["select"]
    # DTZ001 and DTZ007 build a date from given parts; they never read the clock.
    assert {r for r in lint["ignore"] if r.startswith("DTZ")} <= {"DTZ001", "DTZ007"}
    excused = {r for rules in lint["per-file-ignores"].values() for r in rules}
    assert not {r for r in excused if r.startswith("DTZ")}
    marker = "noqa: " + "DTZ"
    for folder in ("src", "tools", "tests"):
        for path in (ROOT / folder).rglob("*.py"):
            assert marker not in path.read_text(encoding="utf-8"), path
