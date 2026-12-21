"""No speed claim without a fresh full result (REQ-LEAD-SPEED-3)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

from tools import speed_claims

TODAY = date(2026, 12, 21)


def _result(root, day: str, *, full: bool = True) -> None:
    folder = root / "docs" / "benchmarks" / "results"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"engines-{day}.json").write_text(json.dumps({"full": full}), encoding="utf-8")


def _check(text: str, root) -> list[str]:
    return [f.why for f in speed_claims.check_text("page.md", text, TODAY, root)]


def test_a_claim_without_a_result_fails(tmp_path):
    assert _check("Stonks is faster than NautilusTrader.", tmp_path) == [
        "a speed claim without a benchmark result"
    ]
    assert _check("LEAN is slower than Stonks on daily bars.", tmp_path)


def test_a_claim_with_a_fresh_full_result_passes(tmp_path):
    _result(tmp_path, "2026-12-01")
    line = "Faster than LEAN on daily bars ([result](benchmarks/results/engines-2026-12-01.json))."
    assert _check(line, tmp_path) == []


def test_an_old_missing_or_partial_result_does_not_back_a_claim(tmp_path):
    _result(tmp_path, "2026-06-01")
    _result(tmp_path, "2026-12-02", full=False)
    old = "Faster than LEAN, see results/engines-2026-06-01.json"
    assert "180 days old" in _check(old, tmp_path)[0]
    gone = "Faster than LEAN, see results/engines-2026-12-03.json"
    assert "does not exist" in _check(gone, tmp_path)[0]
    partial = "Faster than LEAN, see results/engines-2026-12-02.json"
    assert "not a full run" in _check(partial, tmp_path)[0]


def test_a_denial_or_a_general_sentence_is_not_a_claim(tmp_path):
    assert _check("We will not claim to be faster than NautilusTrader.", tmp_path) == []
    assert _check("No page claims Stonks is faster than another engine.", tmp_path) == []
    assert _check("NautilusTrader is fast.", tmp_path) == []


def test_the_repository_makes_no_unbacked_claim():
    findings = speed_claims.check(speed_claims.tracked_files(), datetime.now(UTC).date())
    assert findings == [], "\n".join(map(str, findings))
