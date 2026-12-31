"""A page EDGAR never gives out costs its own unit, not the phases after it.
The real runner and EDGAR source over a fake session and clock."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, Outcome
from stonks.ingest.backfill.budget import CallBudget
from stonks.ingest.backfill.runner import BackfillRunner
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState, Unit, UnitSpec
from stonks.ingest.sources.edgar import EdgarDataSource

START = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
ARCHIVE = "https://www.sec.gov/Archives/"


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class _Session:
    def __init__(self, refuses: Callable[[str], bool]) -> None:
        self.refuses = refuses
        self.asked: list[str] = []

    def get(self, url: str, headers: Any = None, timeout: Any = None) -> Any:
        self.asked.append(url)

        class _Answer:
            status_code = 403 if self.refuses(url) else 200
            content = b"{}"

        return _Answer()


class _Pages(BackfillPhase):
    phase_id = "pages"
    order = 1
    title = "Pages"
    batch_size = 4
    metered = False

    def __init__(self, source: EdgarDataSource) -> None:
        self.source = source

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        return [UnitSpec(f"p{i}") for i in range(10)]

    def estimate(self, unit: Unit) -> int:
        return 0

    def fetch(self, ctx: BackfillContext, unit: Unit) -> Any:
        return self.source._text(f"{ARCHIVE}{unit.key}")

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        return {unit.key: Outcome(rows=1) for unit, _ in fetched}


class _TodayOnly(_Pages):
    phase_id = "today"
    order = 2

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        return [UnitSpec("rates")]

    def fetch(self, ctx: BackfillContext, unit: Unit) -> Any:
        return b""


def _run(state, refuses: Callable[[str], bool], days: int, **options: Any):
    clock = _Clock()
    session = _Session(refuses)
    source = EdgarDataSource(
        user_agent="Jane Trader jane@example.com",
        session=session,
        sleep=lambda s: None,
        clock=lambda: 0.0,
    )
    bstate = BackfillState(state, clock=clock)
    ctx = BackfillContext(
        source=None,  # type: ignore[arg-type]
        lake=None,  # type: ignore[arg-type]
        state=bstate,
        settings=BackfillSettings(network_threads=1),
        make_pipeline=lambda source: None,  # type: ignore[arg-type,return-value]
        clock=clock,
    )
    beats: list[str] = []
    runner = BackfillRunner(
        ctx,
        [_Pages(source), _TodayOnly(source)],
        CallBudget(daily_budget=1000, requests_per_minute=60_000, clock=clock),
        clock=clock,
        sleep=clock.sleep,
        should_stop=lambda: clock.now - START > timedelta(days=days),
        heartbeat=beats.append,
        **options,
    )
    return runner.run(), bstate, session, beats


def test_a_page_that_is_always_refused_fails_with_its_reason_and_the_run_ends(state):
    report, bstate, session, _ = _run(state, lambda url: url.endswith("/p3"), days=3)
    assert report.stopped == "finished"
    [failed], total = bstate.failed_units(["pages"], limit=5)
    assert (failed.key, total) == ("p3", 1)
    assert "403" in (failed.error or "")
    assert session.asked.count(f"{ARCHIVE}p3") == BackfillSettings().max_attempts
    assert bstate.summary()["pages"].done == 9
    assert bstate.summary()["today"].done == 1


def test_a_client_edgar_does_not_accept_leaves_the_phase_and_says_so(state):
    report, bstate, _, beats = _run(state, lambda url: True, days=1, until_budget=True)
    assert report.stopped == "waiting"
    assert "user_agent" in report.detail
    assert bstate.summary()["today"].done == 1
    # nothing is given up on: the name can be corrected
    assert bstate.summary()["pages"].failed == 0

    _, _, _, beats = _run(state, lambda url: True, days=1)
    assert any(b.startswith("waiting until") and "user_agent" in b for b in beats)
