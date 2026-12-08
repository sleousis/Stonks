"""Funds such as ``AT0000494893.EUFUND`` are listed by EODHD with Type
``FUND``. The closed ``AssetClass`` set has no fund class, so they are
stored as ``asset_class='equity'`` with ``security_type='fund'``. Screens
and rule universes that mean stocks filter on ``security_types``."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from pydantic import ValidationError

from stonks.ingest.schemas import STOCK_SECURITY_TYPES
from stonks.ingest.sources.eodhd import _parse_symbol_row
from stonks.lab.universe import UniverseRule, resolve
from stonks.screener.spec import ScreenSpec
from stonks.store.lake import DuckDBLake


def test_an_eufund_listing_is_equity_with_security_type_fund():
    row = {
        "Code": "AT0000494893",
        "Name": "Some Fund",
        "Country": "Austria",
        "Exchange": "EUFUND",
        "Currency": "EUR",
        "Type": "FUND",
        "Isin": "AT0000494893",
    }
    listing = _parse_symbol_row(row, "EUFUND", delisted=False)
    assert listing is not None
    assert listing.asset_class == "equity"
    assert listing.security_type == "fund"


def test_stock_kinds_are_common_stock_and_depositary_receipts():
    assert STOCK_SECURITY_TYPES == ("common_stock", "adr")


def _instruments(lake: DuckDBLake) -> None:
    lake.upsert_instrument_profile(
        pd.DataFrame(
            [
                {"id": "AAPL.US", "asset_class": "equity", "security_type": "common_stock"},
                {"id": "BABA.US", "asset_class": "equity", "security_type": "adr"},
                {"id": "SPY.US", "asset_class": "equity", "security_type": "etf"},
                {"id": "AT0000494893.EUFUND", "asset_class": "equity", "security_type": "fund"},
                # an equity whose kind is not known yet counts as common stock
                {"id": "NEW.US", "asset_class": "equity"},
                {"id": "BTC-USD.CC", "asset_class": "crypto"},
            ]
        )
    )


def test_rule_without_security_types_keeps_every_kind(lake):
    _instruments(lake)
    got = resolve(lake, UniverseRule(asset_classes=("equity",)), date(2026, 1, 1))
    assert "AT0000494893.EUFUND" in got and "SPY.US" in got


def test_rule_security_types_keeps_only_those_equity_kinds(lake):
    _instruments(lake)
    rule = UniverseRule(asset_classes=("equity",), security_types=STOCK_SECURITY_TYPES)
    assert resolve(lake, rule, date(2026, 1, 1)) == ["AAPL.US", "BABA.US", "NEW.US"]


def test_rule_security_types_lets_other_asset_classes_through(lake):
    _instruments(lake)
    got = resolve(lake, {"security_types": ["common_stock"]}, date(2026, 1, 1))
    assert got == ["AAPL.US", "BTC-USD.CC", "NEW.US"]


def test_screen_spec_passes_security_types_to_the_rule():
    spec = ScreenSpec(asset_classes=["equity"], security_types=["common_stock", "adr"])
    assert spec.rule().security_types == ("common_stock", "adr")
    assert ScreenSpec().rule().security_types is None


def test_screen_spec_rejects_an_unknown_security_type():
    with pytest.raises(ValidationError):
        ScreenSpec(security_types=["stock"])  # type: ignore[list-item]
