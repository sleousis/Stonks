"""The option chain ingest is a job like any other: it says how far it is,
and a cancel stops it before the next underlying (REQ-ADV-XC-6)."""

from __future__ import annotations

import threading

from stonks.app.context import AppContext
from stonks.app.ingest import IngestRequest
from stonks.app.services import Services
from tests.unit.test_options_data_budget import _Metered

WAIT = 30


class _Held(_Metered):
    """Waits in the first underlying until the test lets it go."""

    source_id = "fake"

    def __init__(self) -> None:
        super().__init__()
        self.waiting = threading.Event()
        self.release = threading.Event()

    def fetch_option_quotes(self, underlying, since=None, until=None):
        self.waiting.set()
        assert self.release.wait(WAIT)
        return super().fetch_option_quotes(underlying, since, until)


def _step(node: dict, key: str) -> dict | None:
    if node["key"] == key:
        return node
    return next((f for c in node["children"] if (f := _step(c, key)) is not None), None)


def test_a_cancelled_option_ingest_stops_before_the_next_underlying(settings, seeded):
    source = _Held()
    svc = Services.create(AppContext(settings, source_factory=lambda: source))
    svc.start()
    try:
        job = svc.ingest.submit(
            IngestRequest(kind="options", source="eodhd", tickers=["AAA.US", "BBB.US", "CCC.US"])
        )
        assert source.waiting.wait(WAIT)
        running = svc.jobs.get(job.id)
        assert running.status == "running" and running.cancellable
        assert running.progress_tree is not None
        root = running.progress_tree.model_dump(mode="json")["root"]
        fetch = _step(root, "fetch")
        assert fetch is not None and (fetch["total"], fetch["unit"]) == (3, "ticker")
        svc.jobs.cancel(job.id)
        source.release.set()
        assert svc.runner.wait(job.id, timeout=WAIT).status == "cancelled"
        assert source.asked == ["AAA.US"]
        with svc.context.lake() as lake:
            [status] = lake.sql("SELECT status FROM ingest_runs WHERE kind = 'options'")["status"]
        assert status == "cancelled"
    finally:
        source.release.set()
        svc.shutdown()
