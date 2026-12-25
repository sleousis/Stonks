"""REQ-QUAL-I18N-5: the count of direct clock reads under src/ only shrinks."""

from __future__ import annotations

import json
from pathlib import Path

from tools import clock_gate


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = tmp_path / "src" / "stonks" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_counts_direct_reads_per_file_and_skips_the_clock_itself(tmp_path):
    root = _tree(
        tmp_path,
        {
            "a.py": "x = datetime.now(UTC)\ny = datetime.now(tz=UTC)\n",
            "b.py": "x = SYSTEM_CLOCK.now()\n# datetime.now(UTC) in a comment\n",
            "core/clock.py": "return datetime.now(UTC)\n",
        },
    )
    assert clock_gate.direct_reads(root) == {"src/stonks/a.py": 2}


def test_a_new_read_fails_and_a_removed_one_passes(tmp_path):
    root = _tree(tmp_path, {"a.py": "x = datetime.now(UTC)\n", "b.py": "y = 1\n"})
    assert clock_gate.compare(clock_gate.direct_reads(root), {"src/stonks/a.py": 1}) == []
    assert clock_gate.compare({}, {"src/stonks/a.py": 1}) == []

    grown = {"src/stonks/a.py": 2, "src/stonks/b.py": 1}
    problems = clock_gate.compare(grown, {"src/stonks/a.py": 1})
    assert len(problems) == 2
    assert all("SYSTEM_CLOCK" in p for p in problems)


def test_update_writes_the_current_counts(tmp_path):
    root = _tree(tmp_path, {"a.py": "x = datetime.now(UTC)\n"})
    baseline = tmp_path / "baseline.json"
    assert clock_gate.main(["--update"], root=root, baseline=baseline) == 0
    assert json.loads(baseline.read_text(encoding="utf-8")) == {"src/stonks/a.py": 1}
    assert clock_gate.main([], root=root, baseline=baseline) == 0
    (root / "src" / "stonks" / "c.py").write_text("datetime.now(UTC)\n", encoding="utf-8")
    assert clock_gate.main([], root=root, baseline=baseline) == 1


def test_the_repository_holds_no_new_direct_reads():
    """New code asks the Clock seam for the time (SYSTEM_CLOCK, iso_now, today)."""
    current = clock_gate.direct_reads()
    baseline = json.loads(clock_gate.BASELINE.read_text(encoding="utf-8"))
    assert clock_gate.compare(current, baseline) == []
