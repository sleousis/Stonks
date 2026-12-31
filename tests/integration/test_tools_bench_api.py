"""The API latency benchmark against the real seeded server (REQ-QUAL-PERF-1,
REQ-QUAL-PERF-2): every request it times must be one the API accepts."""

from __future__ import annotations

from tools import bench_api


def test_signed_in_people_read_without_an_error():
    out = bench_api.bench_reads(3, 1.0, think_seconds=0.05)
    assert out["errors"] == 0
    assert out["requests"] >= 3
    assert 0 < out["p50_ms"] <= out["p95_ms"] <= out["p99_ms"]


def test_a_live_price_reaches_every_open_page_in_time():
    """REQ-LEAD-LIVE-6, small: from the vendor's send, through the app's one
    stream, to the pages of three people."""
    out = bench_api.bench_prices(3, 3.0, symbols=50, think_seconds=0.2, settle_seconds=4.0)
    assert out["prices"] >= 150 and out["p95_seconds"] < 2.0
    assert out["reads"]["errors"] == 0


def test_every_action_is_timed_to_its_answer():
    out = bench_api.bench_actions(2, batch=3, broker_seconds=0.05)
    for name in ("kill_switch", "ticket_approval", "preview_paper", "preview_live"):
        assert 0 < out[name]["p50_seconds"] <= out[name]["p95_seconds"], name
    # The live preview waits for the broker: the account and the what-if at least.
    assert out["preview_live"]["p50_seconds"] >= 0.1
