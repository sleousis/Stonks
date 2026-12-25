"""One volume basis in the lake (REQ-DATA-ADJ-7, -8): the pipeline refuses
another, each series says what is known, and older bars are found, corrected
on request and put back. Hermetic, on both bar stores."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import nullcontext
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import stonks.store
from stonks.app.market import MarketDataService
from stonks.app.market_breadth import index_closes
from stonks.core.interval import Interval
from stonks.ingest import volume_repair
from stonks.ingest.backfill.base import BackfillContext
from stonks.ingest.backfill.phases.daily_volume import DailyVolumePhase
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState, UnitSpec
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import RawPriceBar
from stonks.ingest.volume_repair import (
    _print_report,
    backup_dir,
    correct_volume,
    main,
    read_backup,
    restore_volume,
    series_with_split,
    volume_report,
)
from stonks.production.prices import load_history
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies._common import get_last_n_bars
from tests.fixtures.universes import FakeListingSource

MIGRATIONS = Path(stonks.store.__file__).parent / "migrations_duckdb"
SPLIT_DAY = date(2024, 6, 10)  # ten for one
DAYS = [d.date() for d in pd.bdate_range("2024-05-01", "2024-07-19")]
TODAY = date(2024, 7, 22)
#: What traded each day, before and after the split. The money stays about the same.
TRADED = {d: 1_000 + i if d < SPLIT_DAY else 10_000 + i for i, d in enumerate(DAYS)}


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def _clock() -> datetime:
    return datetime(2024, 7, 22, 12, tzinfo=UTC)


def _bar(day: date, volume: int | None, ticker: str = "A.US", basis: str = "as_traded"):
    close = 1000.0 if day < SPLIT_DAY else 100.0
    return RawPriceBar(
        ticker=ticker,
        date=day,
        open=close,
        high=close * 1.01,
        low=close * 0.99,
        close=close,
        adj_close=100.0,
        volume=volume,
        volume_basis=basis,  # type: ignore[arg-type]
    )


def _as_traded(ticker: str = "A.US", days: Iterable[date] = DAYS) -> list[RawPriceBar]:
    return [_bar(d, TRADED[d], ticker) for d in days]


def _old_volume(day: date) -> int:
    """What the vendor sent and the lake stored before the rule."""
    return TRADED[day] * 10 if day < SPLIT_DAY else TRADED[day]


def _seed_old(lake: DuckDBLake, ticker: str = "A.US", *, split: bool = True) -> None:
    """A series stored before the rule, with nothing on record about it."""
    frame = pd.DataFrame(
        [{**_bar(d, _old_volume(d), ticker).model_dump(exclude={"volume_basis"})} for d in DAYS]
    )
    lake.upsert_prices(frame)
    lake.con.execute("DELETE FROM bar_series_writes WHERE ticker = ?", [ticker])
    if split:
        _store_split(lake, ticker)


def _store_split(lake: DuckDBLake, ticker: str = "A.US") -> None:
    lake.upsert_stock_splits(pd.DataFrame([{"ticker": ticker, "date": SPLIT_DAY, "ratio": 10.0}]))


def _volumes(lake: DuckDBLake, ticker: str = "A.US") -> dict[date, int]:
    frame = lake.get_prices(ticker, DAYS[0], DAYS[-1])
    return {d: int(v) for d, v in zip(frame["date"], frame["volume"], strict=True)}


def _basis(lake: DuckDBLake, ticker: str = "A.US") -> list[str | None]:
    rows = lake.con.execute(
        "SELECT volume_basis FROM bar_series_writes WHERE ticker = ? AND interval = '1d'"
        " ORDER BY source",
        [ticker],
    ).fetchall()
    return [r[0] for r in rows]


def _unknown(lake: DuckDBLake) -> list[str]:
    """The series with a split the correction would go through."""
    return series_with_split(lake, today=TODAY)[1]


def _pipeline(lake: DuckDBLake, bars: list[RawPriceBar], **kwargs) -> IngestPipeline:
    served: dict[str, list[RawPriceBar]] = {}
    for bar in bars:
        served.setdefault(bar.ticker, []).append(bar)
    return IngestPipeline(FakeListingSource(prices=served), lake, clock=_clock, **kwargs)


# ---- nothing else gets in ---------------------------------------------------------------


def test_the_pipeline_refuses_volume_on_another_basis(lake):
    rows = [_bar(d, _old_volume(d), basis="split_adjusted") for d in DAYS]
    result = _pipeline(lake, rows).run_prices(["A.US"])
    assert result.failed == ("A.US",)
    why = lake.con.execute("SELECT error_detail FROM ingest_runs").fetchone()
    assert why is not None and "only volume as traded" in why[0]
    assert _volumes(lake) == {}


def test_a_fallback_answers_when_the_first_source_has_another_basis(lake):
    primary = FakeListingSource(prices={"A.US": [_bar(DAYS[0], 5, basis="split_adjusted")]})
    fallback = FakeListingSource(prices={"A.US": _as_traded()})
    result = IngestPipeline(primary, lake, fallback=fallback, clock=_clock).run_prices(["A.US"])
    assert not result.failed
    assert _volumes(lake) == TRADED


# ---- what each series says --------------------------------------------------------------------


def test_a_new_series_is_known_to_be_as_traded(lake):
    _store_split(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    assert _basis(lake) == ["as_traded"]
    assert _unknown(lake) == []


def test_a_top_up_does_not_vouch_for_the_bars_behind_it(lake):
    _seed_old(lake)
    _pipeline(lake, _as_traded(days=DAYS[-3:])).run_prices(["A.US"], since=DAYS[-3])
    assert _basis(lake) == [None]
    assert _unknown(lake) == ["A.US"]


def test_older_history_fetched_later_does_not_vouch_for_the_middle(lake):
    _seed_old(lake)
    source = _pipeline(lake, _as_traded(days=DAYS[-3:]))
    source.run_prices(["A.US"], since=DAYS[-3])
    early = [d.date() for d in pd.bdate_range("2024-04-01", "2024-04-30")]
    _pipeline(lake, [_bar(d, 900) for d in early]).run_prices(["A.US"], until=early[-1])
    assert _unknown(lake) == ["A.US"]


def test_a_full_fetch_makes_the_series_known(lake):
    _seed_old(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    assert _basis(lake) == ["as_traded"]
    assert _volumes(lake) == TRADED


def test_a_rescale_does_not_vouch_for_the_bars_it_rewrites(lake):
    """A fallback source tops the series up after a dividend, so the older
    bars get their new adjusted close under its name. Their volume is still
    whatever it was."""
    _seed_old(lake)
    last = DAYS[-3:]
    _pipeline(lake, _as_traded(days=last)).run_prices(["A.US"], since=last[0])
    lake.label_volume_basis("A.US", Interval.DAY_1, None)
    lake.con.execute(
        "UPDATE bar_series_writes SET volume_basis = 'as_traded', first_bar = ?", [last[0]]
    )
    paid = [b.model_copy(update={"adj_close": 99.0}) for b in _as_traded(days=last)]
    _pipeline(lake, paid).run_prices(["A.US"], since=last[0])
    assert lake.get_prices("A.US", DAYS[0], DAYS[0])["adj_close"].iloc[0] == pytest.approx(99.0)
    assert _unknown(lake) == ["A.US"]


def test_a_rescale_keeps_what_is_known_about_a_series(lake):
    """A dividend every quarter must not send a checked series back to the
    correction."""
    _store_split(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    last = DAYS[-3:]
    paid = [b.model_copy(update={"adj_close": 99.0}) for b in _as_traded(days=last)]
    _pipeline(lake, paid).run_prices(["A.US"], since=last[0])
    assert lake.get_prices("A.US", DAYS[0], DAYS[0])["adj_close"].iloc[0] == pytest.approx(99.0)
    assert _unknown(lake) == []


def test_another_source_topping_up_a_known_series_keeps_it_known(lake):
    _store_split(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    lake.upsert_prices(
        pd.DataFrame([_bar(TODAY, 10_500).model_dump(exclude={"volume_basis"})]),
        volume_basis="as_traded",
    )
    assert _basis(lake) == ["as_traded", "as_traded"]
    assert _unknown(lake) == []


def test_a_writer_that_says_nothing_takes_the_label_off(lake):
    _store_split(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    source = lake.bar_writes(["A.US"])["source"].iloc[0]
    old = pd.DataFrame([_bar(DAYS[0], _old_volume(DAYS[0])).model_dump(exclude={"volume_basis"})])
    lake.upsert_bars(
        old.assign(timestamp=pd.to_datetime(old["date"])), interval=Interval.DAY_1, source=source
    )
    assert _unknown(lake) == ["A.US"]


def test_the_migration_claims_nothing_about_daily_bars(tmp_path):
    """Before it, a rescale wrote older bars of another source back under the
    name of the source that topped the series up, so no daily row proves
    where the volume of its bars came from."""
    with DuckDBLake(tmp_path / "old.duckdb") as old:
        old.migrate()
        old.con.execute("ALTER TABLE bar_series_writes DROP COLUMN volume_basis")
        for source, interval in (
            ("yahoo", "1d"),
            ("eodhd", "1d"),
            ("eodhd", "1h"),
            ("yahoo", "1h"),
        ):
            old.con.execute(
                "INSERT INTO bar_series_writes VALUES ('A.US', ?, ?, NULL, ?, ?, ?)",
                [interval, source, DAYS[0], DAYS[-1], DAYS[-1]],
            )
        sql = (MIGRATIONS / "040_volume_basis.sql").read_text("utf-8")
        old.con.execute(sql)
        rows = old.con.execute(
            "SELECT source, interval, volume_basis FROM bar_series_writes ORDER BY ALL"
        ).fetchall()
    assert rows == [
        ("eodhd", "1d", None),
        ("eodhd", "1h", "as_traded"),
        ("yahoo", "1d", None),
        ("yahoo", "1h", "as_traded"),
    ]


# ---- the check --------------------------------------------------------------------------------


def test_the_check_names_the_jump_and_changes_nothing(lake):
    _seed_old(lake)
    _seed_old(lake, "PLAIN.US", split=False)
    before = _volumes(lake)

    report = volume_report(lake, today=TODAY)

    assert (report.with_split, report.unknown, report.calls) == (1, ["A.US"], 2)
    (jump,) = report.jumps
    assert (jump.ticker, jump.ex_date, jump.ratio) == ("A.US", SPLIT_DAY, 10.0)
    assert jump.before_over_after == pytest.approx(10, rel=0.05)
    assert _volumes(lake) == before and not backup_dir(lake).exists()


def test_the_check_says_per_market_and_direction_where_the_fault_shows(lake, capsys):
    """The vendor's rule was checked on large US splits only, so a person
    sees how many of each kind show the fault before correcting anything."""
    _seed_old(lake)
    _seed_reverse(lake, "R.LSE", restated=True)
    _seed_reverse(lake, "S.LSE", restated=False)

    report = volume_report(lake, today=TODAY)

    assert [(s.ticker, s.shows_fault) for s in report.splits] == [
        ("A.US", True),
        ("R.LSE", True),
        ("S.LSE", False),
    ]
    assert [j.ticker for j in report.jumps] == ["A.US", "R.LSE"]
    _print_report(report, limit=5)
    said = capsys.readouterr().out
    assert "US: 1 of 1 split, 0 of 0 reverse splits" in said
    assert "LSE: 0 of 0 splits, 1 of 2 reverse splits" in said
    assert "R.LSE 2024-06-10 split 1 for 10: 0.1 times" in said


def _seed_reverse(lake: DuckDBLake, ticker: str, *, restated: bool) -> None:
    """One new share for ten old ones: 10,000 at 1.00 a day, then 1,000 at 10.00."""
    rows = []
    for day in DAYS:
        before = day < SPLIT_DAY
        close = 1.0 if before else 10.0
        rows.append(
            {
                "ticker": ticker,
                "date": day,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "adj_close": 10.0,
                "volume": 10_000 if before and not restated else 1_000,
            }
        )
    lake.upsert_prices(pd.DataFrame(rows))
    lake.upsert_stock_splits(pd.DataFrame([{"ticker": ticker, "date": SPLIT_DAY, "ratio": 0.1}]))


def test_the_check_finds_nothing_in_as_traded_volume(lake):
    _seed_old(lake)
    correct_volume(lake, "A.US", _as_traded())
    report = volume_report(lake, today=TODAY)
    assert (report.with_split, report.unknown, report.jumps) == (1, [], [])
    # it still looks, so a person sees that the correction worked
    assert [(s.ticker, s.shows_fault) for s in report.on_record] == [("A.US", False)]


def test_the_check_would_show_a_record_that_is_wrong(lake, capsys):
    _seed_old(lake)
    lake.label_volume_basis("A.US", Interval.DAY_1, "as_traded")
    report = volume_report(lake, today=TODAY)
    assert (report.unknown, report.jumps) == ([], [])
    _print_report(report, limit=5)
    assert "In series on record as traded, 1 of 1 splits jump" in capsys.readouterr().out


def test_a_split_before_the_first_bar_or_after_today_is_no_concern(lake):
    _seed_old(lake, split=False)
    lake.upsert_stock_splits(
        pd.DataFrame(
            [
                {"ticker": "A.US", "date": date(2020, 1, 2), "ratio": 2.0},
                {"ticker": "A.US", "date": date(2024, 8, 1), "ratio": 2.0},
            ]
        )
    )
    assert volume_report(lake, today=TODAY).with_split == 0


# ---- the correction ------------------------------------------------------------------------------


def test_the_correction_replaces_only_the_volume_before_the_split(lake):
    _seed_old(lake)
    prices = ["date", "open", "high", "low", "close", "adj_close"]
    before = lake.get_prices("A.US", DAYS[0], DAYS[-1])[prices]
    revisions = len(lake.con.execute("SELECT * FROM bar_revisions").fetchall())

    done = correct_volume(lake, "A.US", _as_traded())

    assert done.changed == sum(d < SPLIT_DAY for d in DAYS) and done.unmatched == 0
    assert _volumes(lake) == TRADED
    pd.testing.assert_frame_equal(lake.get_prices("A.US", DAYS[0], DAYS[-1])[prices], before)
    assert _unknown(lake) == []
    # its own backup holds the old values, not the revision log
    assert len(lake.con.execute("SELECT * FROM bar_revisions").fetchall()) == revisions
    assert done.backup is not None
    saved = read_backup(done.backup)
    assert len(saved) == done.changed
    assert set(saved["old_volume"]) == {_old_volume(d) for d in DAYS if d < SPLIT_DAY}


def test_a_series_topped_up_over_the_split_is_put_on_one_basis(lake):
    """Bars fetched before the split hold what traded, the ones fetched after
    it the restated figure. Only the second kind changes."""
    _seed_old(lake)
    mixed = lake.get_prices("A.US", DAYS[0], DAYS[4])
    mixed["volume"] = [TRADED[d] for d in mixed["date"]]
    lake.upsert_prices(mixed)
    done = correct_volume(lake, "A.US", _as_traded())
    assert done.changed == sum(d < SPLIT_DAY for d in DAYS) - 5
    assert _volumes(lake) == TRADED


def test_running_it_again_changes_nothing(lake):
    _seed_old(lake)
    correct_volume(lake, "A.US", _as_traded())
    again = correct_volume(lake, "A.US", _as_traded())
    assert (again.changed, again.backup) == (0, None)
    assert len(list(backup_dir(lake).glob("*.parquet"))) == 1


def test_bars_the_vendor_no_longer_sends_keep_their_volume(lake):
    _seed_old(lake)
    done = correct_volume(lake, "A.US", _as_traded(days=DAYS[2:]))
    assert done.unmatched == 2
    assert _volumes(lake)[DAYS[0]] == _old_volume(DAYS[0])
    # and the series still says its basis is not known
    assert _unknown(lake) == ["A.US"]


def test_weekly_bars_built_from_the_daily_ones_follow(lake):
    _seed_old(lake)
    lake.aggregate_bars("A.US", Interval.DAY_1, Interval.WEEK_1)
    correct_volume(lake, "A.US", _as_traded())
    assert _weekly_volume(lake) == sum(TRADED.values())


def test_a_stop_before_the_weekly_bars_is_made_good_by_the_next_run(lake, monkeypatch):
    _seed_old(lake)
    lake.aggregate_bars("A.US", Interval.DAY_1, Interval.WEEK_1)
    old_week = _weekly_volume(lake)

    def stop(*_args: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(volume_repair, "_rebuild_derived", stop)
        with pytest.raises(KeyboardInterrupt):
            correct_volume(lake, "A.US", _as_traded())
    assert _unknown(lake) == ["A.US"]
    assert correct_volume(lake, "A.US", _as_traded()).changed == 0
    assert _weekly_volume(lake) == sum(TRADED.values()) and _unknown(lake) == []

    with monkeypatch.context() as patch:
        patch.setattr(volume_repair, "_rebuild_derived", stop)
        with pytest.raises(KeyboardInterrupt):
            restore_volume(lake)
    assert _unknown(lake) == ["A.US"]
    restore_volume(lake)
    assert _weekly_volume(lake) == old_week


def _weekly_volume(lake: DuckDBLake) -> int:
    # the first week is dated its Monday, before the first bar
    weeks = lake.get_bars("A.US", Interval.WEEK_1, date(2024, 1, 1), DAYS[-1])
    return int(weeks["volume"].sum())


def test_a_restore_puts_the_old_volumes_back(lake):
    _seed_old(lake)
    correct_volume(lake, "A.US", _as_traded())
    # a bar written since is not touched
    changed = lake.get_prices("A.US", DAYS[0], DAYS[0]).assign(volume=77)
    lake.upsert_prices(changed)

    restored = restore_volume(lake)

    assert restored == {"A.US": sum(d < SPLIT_DAY for d in DAYS) - 1}
    want = {d: _old_volume(d) for d in DAYS} | {DAYS[0]: 77}
    assert _volumes(lake) == want
    assert _unknown(lake) == ["A.US"]
    assert restore_volume(lake) == {"A.US": 0}


# ---- the backfill phase ------------------------------------------------------------------------------


def _context(lake: DuckDBLake, state: SqliteState, source) -> BackfillContext:
    return BackfillContext(
        source=source,
        lake=lake,
        state=BackfillState(state),
        settings=BackfillSettings(),
        make_pipeline=lambda src: IngestPipeline(src, lake, clock=_clock),
        clock=_clock,
    )


def test_the_phase_lists_and_corrects_the_unknown_series(lake, state):
    _seed_old(lake)
    _seed_old(lake, "PLAIN.US", split=False)
    phase = DailyVolumePhase()
    ctx = _context(lake, state, FakeListingSource(prices={"A.US": _as_traded()}))
    ctx.state.add_units(phase.phase_id, phase.list_units(ctx))
    units = ctx.state.next_units(phase.phase_id, 10)
    assert [u.key for u in units] == ["A.US"]

    out = phase.write(ctx, [(u, phase.fetch(ctx, u)) for u in units])

    assert out["A.US"].error is None and out["A.US"].rows == sum(d < SPLIT_DAY for d in DAYS)
    assert _volumes(lake) == TRADED
    # listed again, it finds nothing left to do
    assert list(phase.list_units(ctx)) == []


def test_a_restored_unit_can_be_corrected_again(state):
    bstate = BackfillState(state)
    bstate.add_units("daily_volume", [UnitSpec("A.US", "US", 0), UnitSpec("B.US", "US", 0)])
    for unit in bstate.next_units("daily_volume", 10):
        bstate.mark_done(unit, calls=2, rows=5)
    assert bstate.reopen("daily_volume", ["A.US"]) == 1
    assert [u.key for u in bstate.next_units("daily_volume", 10)] == ["A.US"]


# ---- the operator entry point ----------------------------------------------------------------------------


def test_check_and_restore_from_the_command_line(lake, state, tmp_path, capsys):
    path = tmp_path / "lake.duckdb"
    config = tmp_path / "stonks.toml"
    config.write_text(
        f"[lake]\npath = '{path.as_posix()}'\n[state]\npath = '{state.path.as_posix()}'\n",
        encoding="utf-8",
    )
    bstate = BackfillState(state)
    bstate.add_units("daily_volume", [UnitSpec("A.US", "US", 0)])
    bstate.mark_done(bstate.next_units("daily_volume", 1)[0], calls=2, rows=5)
    _seed_old(lake)
    lake.close()

    assert main(["check", "--lake", str(path)]) == 0
    said = capsys.readouterr().out
    assert "A.US 2024-06-10 split 10 for 1: 10.1 times as much money before as after" in said
    assert "--phases daily_volume" in said

    with DuckDBLake(path) as again:
        again.migrate()
        correct_volume(again, "A.US", _as_traded())
    assert main(["restore", "--config", str(config)]) == 0
    assert "Add --yes" in capsys.readouterr().out
    assert main(["restore", "--config", str(config), "--yes"]) == 0
    with DuckDBLake(path) as again:
        assert _volumes(again) == {d: _old_volume(d) for d in DAYS}
    # a later correction goes through the ticker again
    assert [u.key for u in bstate.next_units("daily_volume", 1)] == ["A.US"]


# ---- the readers ---------------------------------------------------------------------------------------------


def test_readers_see_steady_dollar_volume_across_the_split(lake):
    """The fault as a strategy and the risk rules met it: ten times the
    volume before a ten for one split."""
    _store_split(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    for frame in (
        get_last_n_bars(lake, "A.US", Interval.DAY_1, DAYS[-1], len(DAYS)),
        load_history(lake, ["A.US"], DAYS[-1])["A.US"].reset_index(),
    ):
        money = frame["close"].to_numpy() * frame["volume"].to_numpy()
        assert money.max() / money.min() < 1.1


def test_the_adjusted_chart_shows_volume_in_todays_shares(lake):
    _store_split(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    market = MarketDataService(SimpleNamespace(lake=lambda: nullcontext(lake)))  # type: ignore[arg-type]

    raw = market.bars("A.US").bars
    adjusted = market.bars("A.US", adjusted=True).bars

    assert [b.volume for b in raw] == [TRADED[d] for d in DAYS]
    assert [b.volume for b in adjusted] == [_old_volume(d) for d in DAYS]
    assert {b.close for b in adjusted} == {100.0}


def test_an_index_split_is_no_distribution_day(lake):
    """Ten times the shares change hands after a ten for one split, for the
    same money, so the day is not heavier than the one before."""
    _store_split(lake)
    _pipeline(lake, _as_traded()).run_prices(["A.US"])
    frame = index_closes(lake, "A.US", DAYS[0], DAYS[-1]).set_index("date")["volume"]
    around = frame[[abs((_day(d) - SPLIT_DAY).days) < 5 for d in frame.index]]
    assert around.max() / around.min() < 1.1


def _day(value: object) -> date:
    return pd.Timestamp(value).date()  # type: ignore[arg-type]
