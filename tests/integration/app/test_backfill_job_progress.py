"""The in-app backfill shows live progress (docs/design/live-progress.md,
4.2): its own tracker, one step per phase counted in units, the calls left
today as the detail, exposed as ``BackfillStatusView.progress``."""

from __future__ import annotations

from stonks.app.backfill_job import BackfillStartRequest
from tests.integration.app.test_backfill_job import (
    PHASES,
    WAIT,
    BlockingVendor,
    _services,
    one_ticker_batches,  # noqa: F401 - autouse fixture
    paid,  # noqa: F401 - fixture
)


def _phase(view, key: str) -> dict:
    tree = view.progress.model_dump(mode="json")
    return next(c for c in tree["root"]["children"] if c["key"] == key)


def test_no_progress_before_a_run(paid):  # noqa: F811
    svc = _services(paid, BlockingVendor())
    try:
        assert svc.backfill.status().progress is None
    finally:
        svc.shutdown()


def test_a_run_shows_one_step_per_phase_while_it_runs(paid):  # noqa: F811
    vendor = BlockingVendor({"BBB.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES, budget=5000))
        assert vendor.waiting.wait(WAIT)
        running = svc.backfill.status()
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        final = svc.backfill.status()
    finally:
        vendor.release.set()
        svc.shutdown()

    assert running.progress is not None
    keys = [c["key"] for c in running.progress.model_dump(mode="json")["root"]["children"]]
    assert keys == PHASES
    assert _phase(running, "symbols")["status"] == "done"
    daily = _phase(running, "daily")
    assert daily["status"] == "running"
    assert daily["unit"] == "unit" and daily["total"] == 4
    assert daily["done"] < 4
    assert "calls left today" in daily["detail"]
    assert "calls left in all" in daily["detail"]

    assert final.state == "finished"
    assert final.progress is not None
    assert final.progress.fraction == 1.0
    assert _phase(final, "daily")["done"] == 4
