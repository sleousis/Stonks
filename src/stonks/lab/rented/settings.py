"""``[lab.rented]``: renting a machine for one lab run (REQ-LEAD-RENT-1, -2)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class RentedMachineSettings(BaseModel):
    """Off by default, and nothing is rented without a yes for that run."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    #: The provider to rent from, a module of ``stonks.lab.rented.providers``.
    #: Empty: none. Stonks ships no provider yet.
    provider: str = ""
    #: Most euros a calendar month (UTC) may cost, tax included.
    month_cap_eur: float = Field(default=20.0, ge=0)
    #: Most euros one run may cost, tax included.
    run_cap_eur: float = Field(default=5.0, ge=0)
    #: Added to a provider's net prices.
    tax_rate: float = Field(default=0.19, ge=0, lt=1)
    #: Longest a machine may live, whatever the caps leave.
    max_hours: int = Field(default=12, ge=1, le=168)
    #: The run is told to stop this long before its machine is deleted, so
    #: the trials it finished are sent back first.
    stop_early_minutes: float = Field(default=10.0, ge=1, le=60)
    #: How long a machine takes to start and fetch the run's data.
    setup_minutes: float = Field(default=10.0, ge=0, le=60)
