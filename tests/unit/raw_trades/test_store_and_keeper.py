"""The store of raw trades and quotes and the live keeper
(REQ-LEAD-TICK-1): at most 20 tickers, oldest days first, and a limit stops
only this store."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError

from stonks.core.clock import FakeClock
from stonks.core.stream import Heartbeat, QuoteTick, TradeTick
from stonks.raw_trades.keeper import RawTradeKeeper
from stonks.raw_trades.settings import MAX_TICKERS, RawTradeSettings
from stonks.raw_trades.store import RawTradeStore, concat_trades
from stonks.streaming.recorder import StreamRecorder

T0 = datetime(2026, 12, 21, 14, 30, tzinfo=UTC)
DAY = T0.date()


def _trades(n: int, start: datetime = T0, *, price: float = 100.0) -> pd.DataFrame:
    base = start.replace(tzinfo=None)
    return pd.DataFrame(
        {
            "timestamp": [base + timedelta(seconds=i) for i in range(n)],
            "price": [price + i for i in range(n)],
            "size": [10.0] * n,
            "seq": list(range(n)),
        }
    )


class _Keeper:
    """A keeper with its clock, its settings and the alerts it sent."""

    def __init__(self, root: Path, **settings: object) -> None:
        self.clock = FakeClock(T0)
        self.alerts: list[object] = []
        self.settings = RawTradeSettings.model_validate(
            {"keep": True, "tickers": ["AAPL.US"], "dir": str(root), "chunk_events": 10} | settings
        )
        self.keeper = RawTradeKeeper(
            lambda: self.settings, clock=self.clock, alert=self.alerts.append
        )
        self.store = RawTradeStore(root)

    def feed(self, n: int, ticker: str = "AAPL.US") -> None:
        for _ in range(n):
            self.keeper(TradeTick(ticker, self.clock.now(), 100.0, 5.0, "test"))
            self.clock.advance(timedelta(milliseconds=100))


# ---- settings ---------------------------------------------------------------


def test_the_defaults_are_off_ninety_days_and_fifty_gigabytes() -> None:
    settings = RawTradeSettings()
    assert (settings.keep, settings.max_days, settings.max_bytes) == (False, 90, 50 * 10**9)


def test_at_most_twenty_tickers_are_kept() -> None:
    RawTradeSettings(tickers=[f"T{i}.US" for i in range(MAX_TICKERS)])
    with pytest.raises(ValidationError):
        RawTradeSettings(tickers=[f"T{i}.US" for i in range(MAX_TICKERS + 1)])


def test_tickers_are_cleaned_and_named_once() -> None:
    assert RawTradeSettings(tickers=[" aapl.us", "AAPL.US"]).tickers == ["AAPL.US"]
    with pytest.raises(ValidationError, match="empty"):
        RawTradeSettings(tickers=[" "])


# ---- the live keeper --------------------------------------------------------


def test_only_chosen_tickers_and_live_ticks_are_kept(tmp_path: Path) -> None:
    k = _Keeper(tmp_path)
    k.feed(3)
    k.feed(3, "MSFT.US")
    k.keeper(QuoteTick("AAPL.US", k.clock.now(), 99.0, 101.0))
    k.keeper(QuoteTick("AAPL.US", k.clock.now(), 98.0, 102.0, delayed=True))
    k.keeper(Heartbeat(k.clock.now()))
    k.keeper.close()
    (row,) = k.store.day_contents(DAY)
    assert (row.ticker, row.trades, row.quotes, row.fetched) == ("AAPL.US", 3, 1, False)
    quotes = k.store.quotes("AAPL.US", T0, T0 + timedelta(hours=1))
    assert quotes[["bid", "ask"]].values.tolist() == [[99.0, 101.0]]


def test_a_change_in_the_console_works_without_a_restart(tmp_path: Path) -> None:
    k = _Keeper(tmp_path, keep=False)
    k.feed(5)
    assert k.store.usage().days == 0
    k.settings = k.settings.model_copy(update={"keep": True})
    k.clock.advance(timedelta(seconds=10))
    k.feed(5)
    k.keeper.close()
    assert k.store.day_contents(DAY)[0].trades == 5


def test_the_oldest_days_go_first(tmp_path: Path) -> None:
    k = _Keeper(tmp_path, max_days=2)
    for back in (3, 2, 1):
        k.store.save_history("AAPL.US", DAY - timedelta(days=back), _trades(5))
    k.feed(10)
    assert k.store.days() == [DAY - timedelta(days=1), DAY]
    assert k.keeper.state == "keeping"
    assert k.alerts == []


def test_the_size_limit_stops_only_this_store_and_says_so(tmp_path: Path) -> None:
    k = _Keeper(tmp_path, max_gb=0.000001)  # one kilobyte
    k.store.save_history("AAPL.US", DAY - timedelta(days=1), _trades(5))
    k.feed(30)  # never raises into the stream
    assert k.keeper.state == "size_limit"
    assert k.store.days() == [DAY]  # yesterday went first, today stays
    status = k.store.read_status()
    assert status is not None and status["state"] == "size_limit"
    (alert,) = k.alerts
    assert "stopped keeping them for today" in alert.message  # type: ignore[attr-defined]
    kept = k.store.day_contents(DAY)[0].trades
    k.feed(30)
    k.keeper.close()
    assert k.store.day_contents(DAY)[0].trades == kept == 10


def test_a_new_day_tries_again(tmp_path: Path) -> None:
    k = _Keeper(tmp_path, max_gb=0.000001)
    k.feed(20)
    assert k.keeper.state == "size_limit"
    k.clock.advance(timedelta(days=1))
    k.feed(3)
    assert k.keeper.state == "keeping"


def test_a_full_disk_stops_only_this_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(self: StreamRecorder, rows: object, target: object) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(StreamRecorder, "_write_chunk", full)
    k = _Keeper(tmp_path)
    k.feed(30)
    assert k.keeper.state == "disk"
    assert len(k.alerts) == 1


def test_two_streams_never_store_a_trade_twice(tmp_path: Path) -> None:
    stream, engine = _Keeper(tmp_path), _Keeper(tmp_path, tickers=["AAPL.US", "MSFT.US"])
    stream.feed(4)
    engine.feed(4)
    engine.feed(2, "MSFT.US")  # a ticker only the engine's stream follows
    engine.keeper.close()
    status = stream.store.read_status()
    assert status is not None and status["state"] == "keeping"  # the stream goes on
    stream.keeper.close()
    assert [(d.ticker, d.trades) for d in stream.store.day_contents(DAY)] == [
        ("AAPL.US", 4),
        ("MSFT.US", 2),
    ]
    status = stream.store.read_status()
    assert status is not None and status["state"] == "off"


def test_the_other_stream_takes_over_when_the_first_ends(tmp_path: Path) -> None:
    first, second = _Keeper(tmp_path), _Keeper(tmp_path)
    first.feed(3)
    second.feed(3)
    first.keeper.close()
    second.clock.advance(timedelta(seconds=10))
    second.feed(2)
    second.keeper.close()
    assert second.store.day_contents(DAY)[0].trades == 5


def test_settings_that_cannot_be_read_change_nothing(tmp_path: Path) -> None:
    k = _Keeper(tmp_path)
    k.feed(1)
    read: Callable[[], RawTradeSettings] = lambda: 1 / 0  # type: ignore[assignment,return-value]  # noqa: E731
    k.keeper._read = read
    k.clock.advance(timedelta(seconds=10))
    k.feed(1)
    k.keeper.close()
    assert k.store.day_contents(DAY)[0].trades == 2


# ---- the store --------------------------------------------------------------


def test_a_fetched_day_replaces_the_live_trades_and_keeps_the_quotes(tmp_path: Path) -> None:
    k = _Keeper(tmp_path)
    k.feed(4)
    k.keeper(QuoteTick("AAPL.US", k.clock.now(), 99.0, 101.0))
    k.keeper.close()
    k.store.save_history("AAPL.US", DAY, _trades(7))
    (row,) = k.store.day_contents(DAY)
    assert (row.trades, row.quotes, row.fetched) == (7, 1, True)
    assert len(k.store.trades("AAPL.US", T0, T0 + timedelta(hours=1))) == 7
    assert k.store.fetched_days("AAPL.US") == {DAY}


def test_trades_are_read_by_time_with_the_end_left_out(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    store.save_history("AAPL.US", DAY, _trades(10))
    found = store.trades("AAPL.US", T0 + timedelta(seconds=2), T0 + timedelta(seconds=5))
    assert found["price"].tolist() == [102.0, 103.0, 104.0]
    assert store.trades("MSFT.US", T0, T0 + timedelta(hours=1)).empty


def test_pruning_touches_only_its_own_files(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    store.save_history("AAPL.US", DAY, _trades(1))
    mine = tmp_path / DAY.isoformat() / "notes.txt"
    mine.write_text("mine", encoding="utf-8")
    other = tmp_path / "holiday photos"
    other.mkdir()
    assert store.prune(0, 0) == []  # the folder is not empty, so it stays
    assert mine.read_text(encoding="utf-8") == "mine"
    assert other.is_dir()


def test_a_ticker_never_names_a_folder(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path)
    path = store.save_history("../../evil", DAY, _trades(1))
    assert path.parent == tmp_path / DAY.isoformat()
    assert store.day_contents(DAY)[0].ticker == "../../evil"


def test_windows_that_share_a_second_count_each_trade_once() -> None:
    whole = _trades(10)
    joined = concat_trades([whole.head(6), whole.tail(6)])
    assert joined["seq"].tolist() == list(range(10))
    assert concat_trades([]).empty


def test_nothing_stored_reads_as_nothing(tmp_path: Path) -> None:
    store = RawTradeStore(tmp_path / "missing")
    assert store.usage().days == 0
    assert store.days() == []
    assert store.read_status() is None
    assert store.trades("AAPL.US", T0, T0 + timedelta(days=1)).empty
    assert store.quotes("AAPL.US", T0, T0 + timedelta(days=1)).empty
    assert store.prune(1, 1) == []
    assert date(2026, 12, 21) not in store.fetched_days("AAPL.US")
