"""Renting a machine for one lab run, within the caps (REQ-LEAD-RENT-1 to -4).

1. :meth:`RentalDesk.quote` says how long the run takes at home and on each
   machine, what that costs with tax, and the money left this month.
2. :meth:`RentalDesk.start` rents the quoted machine only with the
   ``confirm`` code of a quote for the same run. A price, a cap or a month
   that changed since makes a new quote necessary.
3. The whole reserved life of the machine counts against the caps before it
   is asked for, so it cannot pass one: it is deleted at its deadline, by
   itself, whether or not the home PC is there.
4. :meth:`RentalDesk.sweep` runs every 15 minutes. It tells a run near its
   deadline to stop, so the finished trials come back, ends rentals whose
   machine is gone, and deletes every machine of this install that is not
   an open rental.

Only a provider can start a machine (``provider.py``), and none ships.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from stonks.core.clock import SYSTEM_CLOCK
from stonks.lab.rented import store
from stonks.lab.rented.budget import (
    affordable_hours,
    cost_eur,
    month_start,
    started_hours,
    whole_hours,
)
from stonks.lab.rented.provider import (
    MachineOffer,
    MachineOrder,
    MachineProvider,
    ProviderError,
)
from stonks.lab.rented.settings import RentedMachineSettings
from stonks.lab.rented.store import Rental
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.lab.rented")

#: How often :meth:`RentalDesk.sweep` is meant to run (REQ-LEAD-RENT-3).
SWEEP_MINUTES = 15
#: A machine this young without a rental may still be starting.
_STARTING = timedelta(minutes=5)


class RentalRefused(ValueError):
    """Nothing was rented, in words for the person."""


class RunTokens(Protocol):
    """Issues the token of one run and ends it."""

    def issue(self, rental_id: str, expires_at: datetime) -> tuple[str, str]:
        """``(token id, token)`` that can work this one run and nothing
        else, and no longer than ``expires_at``."""
        ...

    def revoke(self, token_id: str) -> None: ...


@dataclass(frozen=True)
class OfferQuote:
    offer: MachineOffer
    #: Hours the run is expected to take there, setup included.
    hours: float
    #: Hours held against the caps, the machine's whole life.
    reserved_hours: int
    #: Euros with tax for the expected and the reserved hours.
    expected_eur: float
    reserved_eur: float
    #: False: the money allows less time than the run is expected to take,
    #: so it is stopped early with its finished trials.
    finishes: bool
    #: What :meth:`RentalDesk.start` needs to rent it. ``None``: the caps
    #: do not leave one hour of it.
    confirm: str | None


@dataclass(frozen=True)
class Quote:
    run_id: str
    home_hours: float
    month_cap_eur: float
    month_left_eur: float
    run_cap_eur: float
    offers: tuple[OfferQuote, ...]


@dataclass(frozen=True)
class Sweep:
    #: Runs told to hand in what they have.
    stopping: tuple[str, ...] = ()
    #: Rentals whose machine is gone or past its deadline.
    ended: tuple[str, ...] = ()
    #: Machines deleted because no open rental names them.
    strays: tuple[str, ...] = ()
    #: Machines the provider did not delete. The next sweep tries again.
    failed: tuple[str, ...] = ()


class RentalDesk:
    def __init__(
        self,
        settings: RentedMachineSettings,
        *,
        provider: MachineProvider | None,
        tokens: RunTokens,
        open_state: Callable[[], AbstractContextManager[SqliteState]],
        stop_run: Callable[[str], object],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self._provider = provider
        self._tokens = tokens
        self._state = open_state
        self._stop_run = stop_run
        self._clock = clock or SYSTEM_CLOCK.now

    def _open_provider(self) -> MachineProvider:
        if not self.settings.enabled:
            raise RentalRefused("Renting machines is off.")
        if self._provider is None:
            raise RentalRefused("No machine provider is set up.")
        return self._provider

    # ---- before -------------------------------------------------------------------

    def month_left(self) -> float:
        with self._state() as state:
            return self._left(state)

    def _left(self, state: SqliteState) -> float:
        spent = store.committed_eur(state, month_start(self._clock()))
        return max(0.0, round(self.settings.month_cap_eur - spent, 2))

    def quote(self, run_id: str, *, home_hours: float, home_cpus: int) -> Quote:
        """What the run would take and cost elsewhere. The time assumes the
        run uses every core and a rented core is as fast as one at home."""
        if not (home_hours > 0 and home_cpus > 0):
            raise RentalRefused("The time this run takes at home is not known yet.")
        provider = self._open_provider()
        left = self.month_left()
        offers = tuple(
            self._offer(run_id, o, left, home_hours * home_cpus)
            for o in sorted(provider.offers(), key=lambda o: (o.hour_eur, o.id))
        )
        s = self.settings
        return Quote(run_id, home_hours, s.month_cap_eur, left, s.run_cap_eur, offers)

    def _offer(
        self, run_id: str, offer: MachineOffer, left: float, core_hours: float
    ) -> OfferQuote:
        s = self.settings
        hours = core_hours / offer.cpus + s.setup_minutes / 60
        margin = s.stop_early_minutes / 60
        most = affordable_hours(offer, month_left_eur=left, settings=s)
        wanted = whole_hours(hours + margin)
        reserved = min(most, wanted)
        expected = whole_hours(hours)
        return OfferQuote(
            offer=offer,
            hours=hours,
            reserved_hours=reserved,
            expected_eur=cost_eur(offer.hour_eur, expected, s.tax_rate),
            reserved_eur=cost_eur(offer.hour_eur, reserved, s.tax_rate) if reserved else 0.0,
            finishes=reserved >= wanted,
            confirm=self._code(run_id, offer, reserved) if reserved else None,
        )

    def _code(self, run_id: str, offer: MachineOffer, hours: int) -> str:
        """The yes to one run on one machine at one price for so long, this
        month."""
        terms = [
            run_id,
            offer.id,
            offer.cpus,
            offer.hour_eur,
            hours,
            self.settings.tax_rate,
            month_start(self._clock()).isoformat(),
        ]
        return hashlib.sha256(json.dumps(terms).encode()).hexdigest()[:16]

    # ---- the rental -----------------------------------------------------------------

    def start(self, run_id: str, *, offer_id: str, reserved_hours: int, confirm: str) -> Rental:
        """Rent the machine a person said yes to, for this run only."""
        provider = self._open_provider()
        offer = next((o for o in provider.offers() if o.id == offer_id), None)
        if offer is None:
            raise RentalRefused("That machine can no longer be rented.")
        if reserved_hours < 1 or confirm != self._code(run_id, offer, reserved_hours):
            raise RentalRefused("The price or the time changed. Read the new quote and confirm it.")
        s, now = self.settings, self._clock()
        rental = Rental(
            id=f"rent_{uuid.uuid4().hex[:16]}",
            run_id=run_id,
            provider=provider.name,
            offer=offer.id,
            hour_eur=offer.hour_eur,
            tax_rate=s.tax_rate,
            reserved_hours=reserved_hours,
            reserved_eur=cost_eur(offer.hour_eur, reserved_hours, s.tax_rate),
            started_at=now,
            delete_at=now + timedelta(hours=reserved_hours),
            machine_id=None,
            token_id=None,
            ended_at=None,
            cost_eur=None,
            end_reason=None,
        )
        with self._state() as state, state.transaction():
            # read and held in one step: two starts cannot share the money
            if any(r.run_id == run_id for r in store.rentals(state, open_only=True)):
                raise RentalRefused("This run already has a machine.")
            if reserved_hours > affordable_hours(
                offer, month_left_eur=self._left(state), settings=s
            ):
                raise RentalRefused("The money left this month no longer covers this machine.")
            store.reserve(state, rental)
        try:
            token_id, token = self._tokens.issue(rental.id, rental.delete_at)
            with self._state() as state:
                store.attach(state, rental.id, token_id=token_id)
            machine = provider.create(MachineOrder(rental.id, offer, rental.delete_at, token))
        except Exception as exc:
            # it may exist all the same: ask, and count it when nobody answers
            _log.warning("rented.create_failed", rental_id=rental.id, error=str(exc))
            self.finish(rental.id, reason="could not start")
            raise RentalRefused("The provider did not start the machine.") from exc
        with self._state() as state:
            store.attach(state, rental.id, machine_id=machine.id)
            started = store.get(state, rental.id)
        assert started is not None
        _log.info("rented.started", rental_id=rental.id, run_id=run_id, eur=rental.reserved_eur)
        return started

    def finish(self, rental_id: str, *, reason: str = "run ended") -> bool:
        """The run is over: end its token and delete its machine with the
        disk. False while the provider does not answer. The money stays held
        then, and the next sweep tries again."""
        with self._state() as state:
            rental = store.get(state, rental_id)
        if rental is None or not rental.is_open:
            return True
        if rental.token_id is not None:
            self._tokens.revoke(rental.token_id)
        provider = self._provider
        if provider is None:
            return False
        try:
            mine = [m for m in provider.machines() if m.rental_id == rental_id]
            for machine in mine:
                provider.delete(machine.id)
        except ProviderError as exc:
            _log.warning("rented.delete_failed", rental_id=rental_id, error=str(exc))
            return False
        self._close(rental, reason, billed=bool(mine) or rental.machine_id is not None)
        return True

    def _close(self, rental: Rental, reason: str, *, billed: bool) -> None:
        ended = min(self._clock(), rental.delete_at)
        hours = min(started_hours(rental.started_at, ended), rental.reserved_hours)
        cost = cost_eur(rental.hour_eur, hours, rental.tax_rate) if billed else 0.0
        with self._state() as state:
            store.close(state, rental.id, at=ended, cost_eur=cost, reason=reason)
        _log.info("rented.ended", rental_id=rental.id, reason=reason, eur=cost)

    # ---- every 15 minutes --------------------------------------------------------------

    def sweep(self) -> Sweep:
        """Works with renting switched off too, so nothing started before the
        switch is left behind."""
        provider = self._provider
        if provider is None:
            return Sweep()
        now = self._clock()
        with self._state() as state:
            tracked = {r.id: r for r in store.rentals(state, open_only=True)}
        existing = list(provider.machines())
        alive = {m.rental_id for m in existing}
        # the warning must land before the deadline, not at the sweep after it
        ahead = timedelta(minutes=self.settings.stop_early_minutes + SWEEP_MINUTES)
        stopping: list[str] = []
        ended: list[str] = []
        failed: list[str] = []
        for rental in tracked.values():
            starting = rental.machine_id is None and now - rental.started_at < _STARTING
            if now >= rental.delete_at or (rental.id not in alive and not starting):
                (ended if self.finish(rental.id, reason="machine gone") else failed).append(
                    rental.id
                )
            elif now >= rental.delete_at - ahead:
                self._stop_run(rental.run_id)
                stopping.append(rental.run_id)
        strays: list[str] = []
        for machine in existing:
            if machine.rental_id in tracked or now - machine.created_at < _STARTING:
                continue
            try:
                provider.delete(machine.id)
                strays.append(machine.id)
            except ProviderError as exc:
                _log.error("rented.stray_not_deleted", machine_id=machine.id, error=str(exc))
                failed.append(machine.id)
        if strays:
            _log.warning("rented.strays_deleted", machines=strays)
        return Sweep(tuple(stopping), tuple(ended), tuple(strays), tuple(failed))
