"""``[connections.crypto]``: the settings every crypto exchange shares.

There is nothing secret here. The keys belong to each person and are sealed
per connection (``broker_credentials``), never read from TOML.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: ESMA's register of authorised crypto firms, the file behind
#: https://www.esma.europa.eu/esmas-activities/digital-finance-and-innovation/markets-crypto-assets-regulation-mica
REGISTER_URL = "https://www.esma.europa.eu/sites/default/files/2024-12/CASPS.csv"


class CryptoConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: Placing orders through an exchange connection. Off: it only reads.
    trading: bool = False
    #: The currency coins are bought and sold in, and the account's own.
    quote_currency: str = "EUR"
    timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    #: The EU register file, read once or twice a day.
    register_url: str = REGISTER_URL
    register_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    #: New buys need a register reading at most this old. A day is the
    #: longest allowed: an exchange that left the register must stop taking
    #: buys within one (REQ-LEAD-COIN-7).
    register_max_age_hours: float = Field(default=24.0, ge=1, le=24)
    #: Orders need key permissions read at most this long ago
    #: (REQ-LEAD-COIN-9).
    key_check_max_age_hours: float = Field(default=24.0, ge=1, le=24)

    @field_validator("quote_currency")
    @classmethod
    def _upper(cls, value: str) -> str:
        value = value.strip().upper()
        if not value.isalnum():
            raise ValueError("quote_currency must be a currency code such as EUR")
        return value

    @field_validator("register_url")
    @classmethod
    def _https(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("register_url must start with https://")
        return value
