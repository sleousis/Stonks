"""The seam a rented machine comes through (REQ-LEAD-RENT-1, -3).

A provider is one module in :mod:`stonks.lab.rented.providers` with one
:class:`MachineProvider` subclass, named in ``[lab.rented] provider``. No
vendor type leaves it. Two promises make it safe to use:

* **A deadline the home PC has no part in.** ``create`` must arrange, before
  it returns, that the machine and its disk are deleted at ``delete_at``
  when nobody asks for it again: a time to live at the provider, or a timer
  on the machine that deletes it through the provider's own API. Turning
  the machine off is not enough, because a machine that is off still costs.
* **Every machine can be found again.** ``machines`` lists every machine
  this install started, by the label ``create`` puts on it, also one whose
  ``create`` call failed half way.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar


class ProviderError(RuntimeError):
    """The provider refused or did not answer."""


@dataclass(frozen=True)
class MachineOffer:
    """A size of machine and what one started hour of it costs."""

    id: str
    cpus: int
    memory_gb: float
    #: Euros for each started hour, without tax.
    hour_eur: float


@dataclass(frozen=True)
class Machine:
    id: str
    #: The rental it was started for, read back from its label.
    rental_id: str
    created_at: datetime
    delete_at: datetime


@dataclass(frozen=True)
class MachineOrder:
    """Everything a machine is told. It holds no person, portfolio, broker
    sign-in or data key (REQ-LEAD-RENT-4)."""

    rental_id: str
    offer: MachineOffer
    delete_at: datetime
    #: The token of this one run. It ends with the run.
    worker_token: str


class MachineProvider(ABC):
    name: ClassVar[str]

    @abstractmethod
    def offers(self) -> Sequence[MachineOffer]:
        """The machines that can be rented now, with today's prices."""

    @abstractmethod
    def create(self, order: MachineOrder) -> Machine:
        """Start a machine that deletes itself at ``order.delete_at``."""

    @abstractmethod
    def machines(self) -> Sequence[Machine]:
        """Every machine this install started that still exists."""

    @abstractmethod
    def delete(self, machine_id: str) -> None:
        """Delete the machine and its disk. A machine that is gone is no
        error."""
