"""Renting a machine for one lab run (REQ-LEAD-RENT-1 to -4). Nothing here
rents anything: the provider is a fake with a clock."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from stonks.config import Settings
from stonks.lab.rented.budget import affordable_hours, cost_eur, started_hours
from stonks.lab.rented.cargo import run_lake, run_order
from stonks.lab.rented.desk import RentalDesk, RentalRefused
from stonks.lab.rented.provider import (
    Machine,
    MachineOffer,
    MachineOrder,
    MachineProvider,
    ProviderError,
)
from stonks.lab.rented.providers import find_provider
from stonks.lab.rented.settings import RentedMachineSettings
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

SMALL = MachineOffer("small", cpus=16, memory_gb=32, hour_eur=0.40)
BIG = MachineOffer("big", cpus=48, memory_gb=192, hour_eur=1.30)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2027, 1, 10, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def forward(self, **time: float) -> None:
        self.now += timedelta(**time)


class FakeProvider(MachineProvider):
    """Machines that delete themselves at their deadline, as the seam asks."""

    name = "fake"

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.offered: list[MachineOffer] = [BIG, SMALL]
        self.running: dict[str, Machine] = {}
        self.orders: list[MachineOrder] = []
        self.down = False
        self.lose_the_answer = False

    def _reach(self) -> None:
        if self.down:
            raise ProviderError("no connection")

    def _expire(self) -> None:
        self.running = {k: m for k, m in self.running.items() if self.clock() < m.delete_at}

    def billing(self) -> list[str]:
        """What the provider sees, connection or not."""
        self._expire()
        return sorted(self.running)

    def offers(self) -> Sequence[MachineOffer]:
        self._reach()
        return self.offered

    def create(self, order: MachineOrder) -> Machine:
        self._reach()
        self.orders.append(order)
        machine = Machine(f"m{len(self.orders)}", order.rental_id, self.clock(), order.delete_at)
        self.running[machine.id] = machine
        if self.lose_the_answer:
            self.down = True
            raise ProviderError("timed out")
        return machine

    def machines(self) -> Sequence[Machine]:
        self._reach()
        self._expire()
        return list(self.running.values())

    def delete(self, machine_id: str) -> None:
        self._reach()
        self.running.pop(machine_id, None)


class Tokens:
    def __init__(self) -> None:
        self.live: dict[str, datetime] = {}

    def issue(self, rental_id: str, expires_at: datetime) -> tuple[str, str]:
        self.live[f"tok_{rental_id}"] = expires_at
        return f"tok_{rental_id}", "secret"

    def revoke(self, token_id: str) -> None:
        self.live.pop(token_id, None)


class World:
    def __init__(self, path, **settings) -> None:
        self.clock = Clock()
        self.provider = FakeProvider(self.clock)
        self.tokens = Tokens()
        self.stopped: list[str] = []
        self.path = path
        with SqliteState(path) as state:
            state.migrate()
        self.desk = self.new_desk(**settings)

    def new_desk(self, **settings) -> RentalDesk:
        return RentalDesk(
            RentedMachineSettings(**{"enabled": True, "provider": "fake"} | settings),
            provider=self.provider,
            tokens=self.tokens,
            open_state=lambda: SqliteState(self.path),
            stop_run=self.stopped.append,
            clock=self.clock,
        )

    def rent(self, run="run_1", offer="small", hours=10.0, cpus=8, desk=None):
        desk = desk or self.desk
        quote = desk.quote(run, home_hours=hours, home_cpus=cpus)
        [o] = [o for o in quote.offers if o.offer.id == offer]
        return desk.start(
            run, offer_id=offer, reserved_hours=o.reserved_hours, confirm=o.confirm or ""
        )


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "state.sqlite")


# ---- off by default, and a yes for each run (REQ-LEAD-RENT-1) ----------------------


def test_renting_is_off_by_default_and_no_provider_ships(world):
    settings = Settings().lab.rented
    assert settings.enabled is False and settings.provider == ""
    assert (settings.month_cap_eur, settings.run_cap_eur) == (20.0, 5.0)
    assert find_provider("") is None and find_provider("fake") is None
    off = world.new_desk(enabled=False)
    with pytest.raises(RentalRefused, match="off"):
        off.quote("run_1", home_hours=10, home_cpus=8)
    with pytest.raises(RentalRefused, match="off"):
        off.start("run_1", offer_id="small", reserved_hours=1, confirm="x")
    assert world.provider.orders == []


def test_a_quote_shows_the_time_at_home_the_rented_time_and_price_and_the_money_left(world):
    quote = world.desk.quote("run_1", home_hours=10.0, home_cpus=8)
    assert quote.home_hours == 10.0 and quote.month_left_eur == 20.0
    small, big = quote.offers  # the cheapest first
    assert small.offer is SMALL
    assert small.hours == pytest.approx(80 / 16 + 1 / 6)
    assert small.reserved_hours == 6 and small.finishes
    assert small.expected_eur == small.reserved_eur == 2.86  # 6 h x 0.40 with 19% tax
    assert big.reserved_hours == 2 and big.reserved_eur == 3.10
    assert world.provider.orders == []


def test_nothing_is_rented_without_the_yes_for_that_run(world):
    quote = world.desk.quote("run_1", home_hours=10.0, home_cpus=8)
    small = quote.offers[0]
    assert small.confirm
    for run, hours, code in (
        ("run_1", small.reserved_hours, ""),
        ("run_2", small.reserved_hours, small.confirm),  # the yes was for another run
        ("run_1", small.reserved_hours + 1, small.confirm),
    ):
        with pytest.raises(RentalRefused, match="confirm"):
            world.desk.start(run, offer_id="small", reserved_hours=hours, confirm=code)
    world.provider.offered = [MachineOffer("small", 16, 32, 0.41)]  # a new price
    with pytest.raises(RentalRefused, match="confirm"):
        world.desk.start("run_1", offer_id="small", reserved_hours=6, confirm=small.confirm)
    assert world.provider.orders == []


def test_a_run_of_unknown_length_has_no_quote(world):
    with pytest.raises(RentalRefused, match="not known"):
        world.desk.quote("run_1", home_hours=0.0, home_cpus=8)


# ---- the caps (REQ-LEAD-RENT-2) ----------------------------------------------------------


def test_a_started_hour_is_a_whole_one_and_tax_is_in():
    at = datetime(2027, 1, 1, tzinfo=UTC)
    assert started_hours(at, at) == 1
    assert started_hours(at, at + timedelta(minutes=61)) == 2
    assert cost_eur(0.40, 1, 0.19) == 0.48  # 0.476, rounded up
    s = RentedMachineSettings()
    assert affordable_hours(BIG, month_left_eur=20.0, settings=s) == 3  # 4.65 of 5 euros
    assert affordable_hours(BIG, month_left_eur=1.0, settings=s) == 0
    assert affordable_hours(SMALL, month_left_eur=20.0, settings=s) == 10
    free = MachineOffer("free", 1, 1, 0.0)
    assert affordable_hours(free, month_left_eur=0.0, settings=s) == s.max_hours


def test_reserved_hours_count_before_they_are_used(world):
    world.rent("run_1")
    assert world.desk.month_left() == pytest.approx(20.0 - 2.86)
    world.clock.forward(minutes=70)
    with SqliteState(world.path) as state:
        [rental_id] = [r["id"] for r in state.sql("SELECT id FROM rented_machines")]
    assert world.desk.finish(rental_id)
    assert world.desk.month_left() == pytest.approx(20.0 - 0.96)  # two started hours


def test_the_month_cap_stops_the_next_rental_and_a_new_month_opens_it(world):
    desk = world.new_desk(month_cap_eur=4.0)
    first = world.rent("run_1", desk=desk)
    quote = desk.quote("run_2", home_hours=10, home_cpus=8)
    small = quote.offers[0]
    assert quote.month_left_eur == 1.14
    assert small.reserved_hours == 2 and not small.finishes  # stops early, never over
    assert quote.offers[1].confirm is None  # not one hour of the big one
    assert desk.finish(first.id)
    world.clock.forward(days=30)
    assert desk.month_left() == 4.0


def test_a_yes_older_than_the_last_rental_cannot_pass_the_cap(world):
    desk = world.new_desk(month_cap_eur=4.0)
    old = desk.quote("run_2", home_hours=10, home_cpus=8).offers[0]
    world.rent("run_1", desk=desk)
    with pytest.raises(RentalRefused, match="no longer covers"):
        desk.start(
            "run_2", offer_id="small", reserved_hours=old.reserved_hours, confirm=old.confirm or ""
        )
    assert len(world.provider.orders) == 1


def test_a_run_has_one_machine(world):
    world.rent("run_1")
    with pytest.raises(RentalRefused, match="already"):
        world.rent("run_1")


def test_the_run_is_told_to_stop_before_the_machine_goes(world):
    rental = world.rent("run_1")
    world.clock.forward(hours=5)
    assert world.desk.sweep().stopping == ()
    seen = []
    while world.clock() < rental.delete_at:
        seen += world.desk.sweep().stopping
        world.clock.forward(minutes=15)
    assert seen and world.stopped[0] == "run_1"
    # the first word came at least ten minutes before the deadline
    assert world.provider.billing() == []
    assert world.desk.sweep().ended == (rental.id,)
    assert world.desk.month_left() == pytest.approx(20.0 - 2.86)


# ---- nothing left billing (REQ-LEAD-RENT-3) -------------------------------------------------


def test_the_drill_without_a_home_connection_ends_with_no_machine(world):
    rental = world.rent("run_1")
    world.provider.down = True  # the home line is cut, no sweep gets through
    world.clock.forward(hours=2)
    with pytest.raises(ProviderError):
        world.desk.sweep()
    assert world.desk.finish(rental.id) is False
    assert world.provider.billing() == ["m1"]
    assert world.desk.month_left() == pytest.approx(20.0 - 2.86)  # still held
    world.clock.forward(hours=4)
    assert world.provider.billing() == []  # it deleted itself
    world.provider.down = False
    assert world.desk.sweep().ended == (rental.id,)


def test_the_sweep_deletes_a_machine_nobody_tracks(world):
    world.provider.create(
        MachineOrder("rent_lost", SMALL, world.clock() + timedelta(hours=9), "secret")
    )
    mine = world.rent("run_1")
    assert world.desk.sweep().strays == ()  # it may still be starting
    world.clock.forward(minutes=15)
    assert world.desk.sweep().strays == ("m1",)
    assert world.provider.billing() == ["m2"]
    assert world.desk.finish(mine.id)


def test_the_sweep_works_after_renting_is_switched_off(world):
    world.provider.create(
        MachineOrder("rent_lost", SMALL, world.clock() + timedelta(hours=9), "secret")
    )
    world.clock.forward(minutes=15)
    assert world.new_desk(enabled=False).sweep().strays == ("m1",)


def test_a_machine_whose_start_was_never_answered_is_deleted(world):
    world.provider.lose_the_answer = True
    with pytest.raises(RentalRefused, match="did not start"):
        world.rent("run_1")
    assert world.provider.billing() == ["m1"]
    assert world.desk.month_left() == pytest.approx(20.0 - 2.86)  # held while unsure
    world.provider.down = False
    world.clock.forward(hours=6)
    assert len(world.desk.sweep().ended) == 1
    assert world.provider.billing() == []


# ---- what it gets (REQ-LEAD-RENT-4) ------------------------------------------------------------


def test_the_token_and_the_machine_end_with_the_run(world):
    rental = world.rent("run_1")
    assert list(world.tokens.live.values()) == [rental.delete_at]
    assert world.desk.finish(rental.id)
    assert world.tokens.live == {} and world.provider.billing() == []
    assert world.desk.finish(rental.id)  # twice is once


def test_the_order_names_the_run_and_no_person():
    request = {
        "class_path": "stonks.strategies.examples.momentum:Momentum",
        "universe": ["A.US"],
        "budget": 5,
        "owner_id": "u_1",
        "portfolio_id": "pf_1",
        "universe_id": "my-list",
        "api_key": "x",
    }
    assert set(run_order(request)) == {"class_path", "universe", "budget"}


def test_the_lake_that_leaves_holds_only_the_runs_names_and_bars(tmp_path):
    days = pd.bdate_range("2026-01-01", periods=30)
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        for ticker in ("A.US", "B.US"):
            lake.upsert_prices(
                pd.DataFrame(
                    {
                        "ticker": ticker,
                        "date": [d.date() for d in days],
                        "open": 1.0,
                        "high": 1.0,
                        "low": 1.0,
                        "close": 1.0,
                        "adj_close": 1.0,
                        "volume": 1.0,
                    }
                )
            )
        end = days[9].date()
        with run_lake(lake, ["A.US"], end=end) as cargo, cargo.open() as sent:
            rows = sent.con.execute("SELECT DISTINCT ticker FROM bars").fetchall()
            last = sent.con.execute("SELECT MAX(timestamp) FROM bars").fetchone()
    assert rows == [("A.US",)]
    assert last is not None and pd.Timestamp(last[0]).date() == end
