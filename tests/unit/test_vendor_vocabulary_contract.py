"""REQ-DATA-SRC-7: every adapter maps vendor strings onto the normalized
literals of the vendor-neutral schemas, and vendor-only fields with no
cross-vendor analogue are never stored.

A schema's ``Literal`` field rejects an unknown value at parse time. This
contract checks the other side: each adapter's own mapping table only
produces values that the schema field it feeds accepts, so a new adapter (or
a new entry) that maps a vendor string wrongly fails here, not in a run."""

from __future__ import annotations

import inspect
import typing
from collections.abc import Iterable

import pydantic
import pytest

from stonks.ingest import calendar_schemas, filing_schemas, reference_schemas, schemas
from stonks.ingest.sources import eodhd, eodhd_calendar, eodhd_reference, yahoo


def _allowed(model: type[pydantic.BaseModel], field: str) -> set[str]:
    """The literal values ``model.field`` accepts (``None`` dropped)."""
    out: set[str] = set()
    stack = [model.model_fields[field].annotation]
    while stack:
        node = stack.pop()
        if typing.get_origin(node) is typing.Literal:
            out.update(a for a in typing.get_args(node) if isinstance(a, str))
        else:
            stack.extend(typing.get_args(node))
    assert out, f"{model.__name__}.{field} is not a Literal field"
    return out


def _values(table: object) -> Iterable[str]:
    if isinstance(table, dict):
        return table.values()
    return (pair[1] for pair in table)  # type: ignore[union-attr]


# (adapter table, schema model, field it fills)
_CONTRACTS = [
    ("eodhd._FREQUENCY_MAP", eodhd._FREQUENCY_MAP, schemas.IncomeStatementRow, "frequency"),
    ("eodhd._INVOLVEMENT_MAP", eodhd._INVOLVEMENT_MAP, schemas.EsgActivityRow, "involvement"),
    ("eodhd._MACRO_PERIOD_MAP", eodhd._MACRO_PERIOD_MAP, schemas.MacroIndicatorRow, "period"),
    (
        "eodhd._BEFORE_AFTER_MARKET_MAP",
        eodhd._BEFORE_AFTER_MARKET_MAP,
        schemas.EarningsAnnouncementRow,
        "before_after_market",
    ),
    (
        "eodhd._PERIOD_RELATIVE_MAP",
        eodhd._PERIOD_RELATIVE_MAP,
        schemas.AnalystForecastRow,
        "period_relative",
    ),
    (
        "eodhd._SECURITY_TYPE_KEYWORDS",
        eodhd._SECURITY_TYPE_KEYWORDS,
        schemas.TickerProfile,
        "security_type",
    ),
    ("yahoo._SECURITY_TYPE_MAP", yahoo._SECURITY_TYPE_MAP, schemas.TickerProfile, "security_type"),
]


@pytest.mark.parametrize(
    ("name", "table", "model", "field"), _CONTRACTS, ids=[c[0] for c in _CONTRACTS]
)
def test_each_adapter_table_maps_onto_the_schema_literals(name, table, model, field):
    produced = set(_values(table))
    assert produced, name
    assert produced <= _allowed(model, field), f"{name} maps outside {model.__name__}.{field}"


#: Vendor-only fields with no cross-vendor analogue (CLAUDE.md): never a
#: column of any ingest schema, under any spelling.
_VENDOR_ONLY = {"home_category", "homecategory", "logo_url", "logourl", "logo"}


def _schema_models() -> list[type[pydantic.BaseModel]]:
    out: list[type[pydantic.BaseModel]] = []
    for module in (schemas, calendar_schemas, filing_schemas, reference_schemas):
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, pydantic.BaseModel) and obj.__module__ == module.__name__:
                out.append(obj)
    return out


def test_no_schema_stores_a_vendor_only_field():
    models = _schema_models()
    assert len(models) > 20
    for model in models:
        names = {n.lower() for n in model.model_fields}
        assert not names & _VENDOR_ONLY, f"{model.__name__} stores {names & _VENDOR_ONLY}"


def test_column_names_use_domain_terms_not_vendor_shapes():
    """Columns are snake_case domain words (``change_pct``, not EODHD's
    ``change_p`` or camelCase vendor keys)."""
    for model in _schema_models():
        for name in model.model_fields:
            assert name == name.lower(), f"{model.__name__}.{name} is not snake_case"
            assert not name.endswith("_p"), f"{model.__name__}.{name} is a vendor abbreviation"


def test_the_calendar_and_reference_adapters_also_map_onto_literals():
    comparisons = set(eodhd_calendar._COMPARISONS.values())
    assert comparisons <= set(typing.get_args(calendar_schemas.Comparison))
    measures = set(eodhd_reference._BILL_MEASURES.values())
    assert measures <= set(typing.get_args(reference_schemas.TreasuryMeasure))
    curves = {curve for curve, _ in eodhd_reference._LONG_TERM.values()}
    assert curves <= set(typing.get_args(reference_schemas.TreasuryCurve))
