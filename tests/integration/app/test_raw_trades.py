"""Raw trades over the API (REQ-LEAD-TICK-1, -2, -3): what is stored against
the limits, the plan before a fetch, the fetch as a job and bars of seconds."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.raw_trades import RawTradeService, RawTradesRange
from stonks.auth.policy import PermissionDenied
from stonks.auth.principal import Principal
from stonks.core.clock import FakeClock
from stonks.core.stream import TradeTick
from stonks.ingest.sources.base import PlanLacksDataError
from stonks.raw_trades.keeper import RawTradeKeeper
from stonks.raw_trades.settings import RawTradeSettings
from stonks.raw_trades.store import RawTradeStore
from stonks.store.lake import DuckDBLake
from tests.integration.app.conftest import FakeDataSource
from tests.integration.app.test_api import AUTH, LOOPBACK, _wait_job

MONDAY = date(2026, 3, 16)
RANGE = {"ticker": "UP.US", "start": "2026-03-16", "end": "2026-03-18"}


class TradeSource(FakeDataSource):
    """A vendor with one trade a minute, or a plan without trades."""

    def __init__(self, *, refuses: bool = False) -> None:
        super().__init__()
        self.refuses = refuses
        self.calls = 0

    def serves_trades(self, ticker: str) -> bool:
        return ticker.endswith(".US")

    def fetch_trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        self.calls += 1
        if self.refuses:
            raise PlanLacksDataError("The plan of this install has no trades.")
        minutes = int((end - start).total_seconds() // 60)
        base = start.astimezone(UTC).replace(tzinfo=None)
        return pd.DataFrame(
            {
                "timestamp": [base + timedelta(minutes=i) for i in range(minutes)],
                "price": [100.0 + i for i in range(minutes)],
                "size": [10.0] * minutes,
                "seq": list(range(minutes)),
            }
        )


@pytest.fixture
def source() -> TradeSource:
    return TradeSource()


@pytest.fixture
def raw_settings(settings, tmp_path):
    settings.raw_trades = RawTradeSettings(
        keep=True, tickers=["UP.US", "OTHER.US"], dir=str(tmp_path / "raw")
    )
    return settings


@pytest.fixture
def client(raw_settings, seeded, source):
    raw_settings.api.allowed_hosts = ["testserver"]
    app = create_app(raw_settings, source_factory=lambda: source)
    with TestClient(app, client=LOOPBACK, headers=AUTH) as c:
        yield c


def test_the_plan_comes_first_and_the_fetch_fills_the_store(client, source) -> None:
    plan = client.post("/api/raw-trades/plan", json=RANGE).json()
    assert (plan["days"], plan["calls"], plan["held"], plan["refused"]) == (3, 39, 0, None)
    assert plan["trades"] > 0 and plan["bytes"] > 0 and plan["seconds"] > 0
    assert source.calls == 0

    started = client.post("/api/raw-trades/fetch", json=RANGE)
    assert started.status_code == 202, started.text
    job = _wait_job(client, started.json()["id"])
    assert job["status"] == "succeeded", job
    result = client.get(f"/api/raw-trades/jobs/{job['id']}/result").json()
    assert (result["days"], result["trades"], result["stopped"]) == (3, 3 * 390, None)

    view = client.get("/api/raw-trades").json()
    assert view["days"] == 3
    assert view["contents"][0] == {
        "day": "2026-03-18",
        "ticker": "UP.US",
        "trades": 390,
        "quotes": 0,
        "fetched": True,
    }
    assert client.post("/api/raw-trades/plan", json=RANGE).json()["held"] == 3
    again = client.post("/api/raw-trades/fetch", json=RANGE)
    assert again.status_code == 422 and "already here" in again.json()["detail"]


def test_the_fetch_is_in_the_audit_log(client) -> None:
    job = client.post("/api/raw-trades/fetch", json=RANGE).json()
    _wait_job(client, job["id"])
    rows = client.get("/api/audit", params={"action": "raw_trades.fetch"}).json()["items"]
    assert [r["target_id"] for r in rows] == [job["id"]]


def test_a_plan_without_trades_gets_a_plain_sentence(client, source) -> None:
    source.refuses = True
    job = _wait_job(client, client.post("/api/raw-trades/fetch", json=RANGE).json()["id"])
    assert job["status"] == "failed"
    assert job["error"] == "The plan of this install has no trades."


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"ticker": "SAP.XETRA"}, "US listings only"),
        ({"start": "2026-03-19"}, "before the first day"),
        ({"start": "2024-01-02"}, "at most a year"),
        ({"start": "2026-03-14", "end": "2026-03-15"}, "no trading day"),
    ],
)
def test_a_range_that_cannot_be_fetched_says_why(client, change, words) -> None:
    resp = client.post("/api/raw-trades/plan", json=RANGE | change)
    assert resp.status_code == 422
    assert words in resp.json()["detail"]


def test_a_range_over_the_limit_is_refused_before_a_call(client, raw_settings, source) -> None:
    raw_settings.raw_trades.max_days = 2
    plan = client.post("/api/raw-trades/plan", json=RANGE).json()
    assert "room for 2 days" in plan["refused"]
    assert client.post("/api/raw-trades/fetch", json=RANGE).status_code == 422
    assert source.calls == 0


def test_bars_of_seconds_come_from_the_stored_trades(client) -> None:
    _wait_job(client, client.post("/api/raw-trades/fetch", json=RANGE).json()["id"])
    got = client.get("/api/raw-trades/UP.US/bars", params={"day": "2026-03-16", "seconds": 30})
    body = got.json()
    assert len(body["bars"]) == 390 and body["truncated"] is False
    assert body["bars"][0] == {
        "timestamp": "2026-03-16T13:30:00Z",
        "open": 100.0,
        "high": 100.0,
        "low": 100.0,
        "close": 100.0,
        "volume": 10.0,
        "trades": 1,
    }
    after = client.get(
        "/api/raw-trades/UP.US/bars",
        params={"day": "2026-03-16", "seconds": 5, "after": "2026-03-16T19:58:00Z"},
    ).json()
    assert len(after["bars"]) == 2
    wrong = client.get("/api/raw-trades/UP.US/bars", params={"day": "2026-03-16", "seconds": 10})
    assert wrong.status_code == 422 and "1, 5, 15 or 30" in wrong.json()["detail"]


# ---- who may read what (LEAD7) ----------------------------------------------


def _principal(role: str) -> Principal:
    from stonks.accounts import Role
    from stonks.auth.principal import ROLE_SCOPES

    r = Role(role)
    return Principal.create(
        user_id=f"u_{role}", kind="human", role=r, scopes=ROLE_SCOPES[r], mfa_fresh=False, via="t"
    )


def _service(raw_settings, now: datetime) -> RawTradeService:
    return RawTradeService(
        AppContext(raw_settings, source_factory=TradeSource), clock=FakeClock(now)
    )


def test_only_who_may_see_live_prices_reads_the_seconds_of_today(raw_settings, seeded) -> None:
    """An admin who does not hold the data key is refused too (REQ-LEAD-LIVE-9)."""
    now = datetime(2026, 3, 16, 15, 0, tzinfo=UTC)
    store = RawTradeStore(raw_settings.raw_trades.dir)
    store.save_history("UP.US", MONDAY, TradeSource().fetch_trades(
        "UP.US", datetime(2026, 3, 16, 13, 30, tzinfo=UTC), datetime(2026, 3, 16, 14, 0, tzinfo=UTC)
    ))  # fmt: skip
    today, tomorrow = _service(raw_settings, now), _service(raw_settings, now + timedelta(days=1))
    trader, admin = _principal("trader"), _principal("admin")
    for person in (trader, admin):
        with pytest.raises(PermissionDenied, match="holder of its data key"):
            today.bars(person, "UP.US", day=MONDAY, seconds=5)
    holder = RawTradeService(
        AppContext(raw_settings, source_factory=TradeSource),
        clock=FakeClock(now),
        sees_stream=lambda p: p.user_id == admin.user_id,
    )
    assert len(holder.bars(admin, "UP.US", day=MONDAY, seconds=5).bars) == 30
    assert len(tomorrow.bars(trader, "UP.US", day=MONDAY, seconds=5).bars) == 30


def test_a_trader_neither_sees_nor_fetches_the_store(raw_settings, seeded) -> None:
    service = _service(raw_settings, datetime(2026, 3, 20, tzinfo=UTC))
    trader = _principal("trader")
    with pytest.raises(PermissionDenied):
        service.view(trader)
    with pytest.raises(PermissionDenied):
        service.plan(trader, RawTradesRange.model_validate(RANGE))


# ---- the state of the live part ---------------------------------------------


def test_the_view_says_what_the_keeper_does(raw_settings, seeded) -> None:
    clock = FakeClock(datetime(2026, 3, 16, 14, 0, tzinfo=UTC))
    raw_settings.streaming.enabled = True
    raw_settings.streaming.tickers = ["UP.US"]
    service = RawTradeService(AppContext(raw_settings), clock=clock)
    admin = _principal("admin")
    waiting = service.view(admin)
    assert (waiting.state, waiting.not_streamed) == ("waiting", ["OTHER.US"])
    # held or watched, so the app's stream follows it without being told to
    held = RawTradeService(AppContext(raw_settings), clock=clock, following=lambda: ["OTHER.US"])
    assert held.view(admin).not_streamed == []

    raw_settings.raw_trades.max_gb = 0.000001
    raw_settings.raw_trades.chunk_events = 10
    keeper = RawTradeKeeper(lambda: raw_settings.raw_trades, clock=clock)
    keeper(TradeTick("UP.US", clock.now(), 100.0, 1.0))
    assert service.view(admin).state == "keeping"
    for _ in range(12):
        keeper(TradeTick("UP.US", clock.now(), 100.0, 1.0))
    assert service.view(admin).state == "size_limit"
    clock.advance(timedelta(days=1))
    assert service.view(admin).state == "waiting"
    raw_settings.raw_trades.keep = False
    assert service.view(admin).state == "off"


def test_the_estimate_reads_the_stored_volume(raw_settings, seeded) -> None:
    service = _service(raw_settings, datetime(2026, 3, 20, tzinfo=UTC))
    asked = RawTradesRange.model_validate(RANGE)
    plan = service.plan(_principal("admin"), asked)
    assert plan.days_without_volume == 0  # the workspace has 1,000,000 shares a day
    with DuckDBLake(raw_settings.lake.path) as lake:
        lake._con.execute("DELETE FROM bars WHERE ticker = 'UP.US' AND timestamp >= '2026-03-17'")
    assert service.plan(_principal("admin"), asked).days_without_volume == 2


def test_today_is_not_fetched(raw_settings, seeded) -> None:
    service = _service(raw_settings, datetime(2026, 3, 18, 12, 0, tzinfo=UTC))
    with pytest.raises(ValidationError, match="not complete yet"):
        service.plan(_principal("admin"), RawTradesRange.model_validate(RANGE))
