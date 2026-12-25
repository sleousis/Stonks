"""The live stream feeds the store of raw trades (REQ-LEAD-TICK-1), and a
stopped store never stops the stream."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from stonks.config import Settings
from stonks.config_overrides.catalog import catalog
from stonks.raw_trades.keeper import RawTradeKeeper
from stonks.raw_trades.settings import RawTradeSettings
from stonks.raw_trades.store import RawTradeStore
from tests.unit.streaming.test_runner import OPEN, at, runner, stored, trade
from tests.unit.streaming.test_runner import lake as lake


def _keeper(root: Path, **over: object) -> RawTradeKeeper:
    cfg = RawTradeSettings.model_validate(
        {"keep": True, "tickers": ["A.US"], "dir": str(root)} | over
    )
    return RawTradeKeeper(lambda: cfg)


def test_a_stream_keeps_its_trades_and_writes_the_rest_at_the_end(lake, tmp_path) -> None:
    keeper = _keeper(tmp_path / "raw")
    session = [trade(s) for s in (1, 2, 61, 62)]
    r, _, _ = runner([session], lake=lake, finite=True, subscribers=[keeper])
    r.run()
    store = RawTradeStore(tmp_path / "raw")
    assert len(store.trades("A.US", OPEN, OPEN + timedelta(hours=1))) == 4
    assert len(stored(lake)) == 2


def test_a_store_that_cannot_write_leaves_the_bars_alone(lake, tmp_path) -> None:
    blocked = tmp_path / "raw"
    blocked.write_text("a file where the folder should be", encoding="utf-8")
    keeper = _keeper(blocked, chunk_events=10)
    session = [trade(s) for s in range(1, 121)]
    r, _, _ = runner([session], lake=lake, finite=True, subscribers=[keeper])
    r.run()
    assert keeper.state == "disk"
    assert len(stored(lake)) >= 2


def test_the_store_moves_with_the_data_folder(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path))
    assert Path(Settings.load().raw_trades.dir) == tmp_path / "raw_trades"


def test_an_admin_sets_the_switch_and_the_limits_in_the_console() -> None:
    keys = {item.key for item in catalog()}
    assert {
        "raw_trades.keep",
        "raw_trades.tickers",
        "raw_trades.max_days",
        "raw_trades.max_gb",
    } <= keys


def test_times_used_here_are_in_the_session() -> None:
    assert at(1) > OPEN
