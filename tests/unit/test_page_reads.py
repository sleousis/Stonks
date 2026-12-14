"""``tools/page_reads.py`` (REQ-ADV-XC-9): the reads behind the options and
engine pages against a 500 ms budget. It warns and never blocks (ADV12)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.page_reads import PAGE_READS, main, page_paths, time_reads

ROOT = Path(__file__).resolve().parents[2]


def _answers(path: str) -> object:
    if path.startswith("/api/options/underlyings"):
        return {"items": [{"underlying": "BRK/B.US"}]}
    return {}


def test_every_read_is_a_route_of_the_api():
    routes = json.loads((ROOT / "web/openapi.json").read_text(encoding="utf-8"))["paths"]
    for paths in PAGE_READS.values():
        for path in paths:
            assert "get" in routes[path.split("?")[0]], path


def test_the_chain_read_takes_the_first_stored_underlying():
    paths, skipped = page_paths("options", _answers)
    assert "/api/options/chains/BRK%2FB.US" in paths and skipped == []


def test_without_a_stored_chain_that_read_is_left_out():
    paths, skipped = page_paths("options", lambda _path: {"items": []})
    assert skipped == ["/api/options/chains/{underlying}"]
    assert not any("chains" in p for p in paths)


def test_timings_count_errors_apart():
    now = iter([0.0, 0.1, 1.0, 1.3, 2.0])

    calls = iter([None, None, OSError("down")])

    def fetch(_path: str) -> object:
        outcome = next(calls)
        if outcome is not None:
            raise outcome
        return {}

    [row] = time_reads(["/a"], fetch, times=3, clock=lambda: next(now))
    assert (row.samples, row.errors) == (2, 1)
    assert row.p50_ms == pytest.approx(200.0)
    assert row.p95_ms == pytest.approx(290.0)


def test_a_slow_read_warns_and_a_failed_one_fails(monkeypatch, capsys):
    import tools.page_reads as mod

    monkeypatch.setattr(mod, "BUDGET_MS", -1.0)
    assert main(["--page", "engine", "--times", "1"], fetch=_answers) == 0
    err = capsys.readouterr().err
    assert err.count("warning: ") == len(PAGE_READS["engine"])

    def down(_path: str) -> object:
        raise OSError("down")

    assert main(["--page", "engine", "--times", "1"], fetch=down) == 1
    assert "failed 1 times" in capsys.readouterr().err
