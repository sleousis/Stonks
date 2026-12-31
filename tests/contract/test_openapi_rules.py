"""Rules over the whole REST contract, read from the app's OpenAPI spec.

- Field names are snake_case domain terms, never vendor names
  (REQ-API-CORE-10, CLAUDE.md vendor-agnostic schemas).
- A read that takes ``as_of`` says which ``as_of`` it used (REQ-API-LIST-6).
- A money field sits next to a currency field, or its description says which
  currency it is in (REQ-API-CORE-14).
- A delete answers 204 with no body; the few that answer what they did
  are listed with the reason (REQ-API-WRITE-8).
- A route that acts on many items answers ``ok`` and ``failed`` lists, each
  failure a ``BulkFailure`` with a plain reason (REQ-API-ERR-10).
"""

from __future__ import annotations

import json
import re
from functools import cache
from typing import Any

from stonks.api.openapi import render_openapi
from stonks.app.assistant_views import Camel
from stonks.assistant.tasks import _Schedule

_REF = "#/components/schemas/"
_SNAKE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")

#: Vendor field names that must never reach the contract: the domain term
#: is on the right (CLAUDE.md, vendor-agnostic schemas).
VENDOR_FIELDS: dict[str, str] = {
    "change_p": "change_pct",
    "adjusted_close": "adj_close",
    "adjclose": "adj_close",
    "total_shares": "total_shares_pct",
    "home_category": "(EODHD only, not added)",
    "logo_url": "(EODHD only, not added)",
    "exchange_short_name": "exchange",
    "gic_sector": "sector",
    "gic_industry": "industry",
    "fulltime_employees": "employees",
    "regular_market_price": "price",
    "previous_close_price": "prev_close",
}

#: Fields named by a standard outside Stonks, kept as the standard spells them.
STANDARD_NAMES: dict[tuple[str, str], str] = {
    ("PushSubscriptionRequest", "expirationTime"): "the browser's PushSubscription.toJSON()",
}

#: Reads that take ``as_of`` and answer a file, not JSON: the file name
#: carries the day.
AS_OF_IN_FILE_NAME = {
    ("get", "/api/tax/exports/lots"),
    ("get", "/api/exports/universe-members"),
}

#: Deletes that answer 200 with a body, and why. The list may only shrink.
DELETES_WITH_A_BODY: dict[str, str] = {
    "deleteUser": "says whether the account was purged or erased",
    "deleteConnection": "names the portfolios it archived and the broker side outcome",
    "clearAlertEmail": "answers the preferences after the change",
    "deleteDraft": "answers the deleted draft (its strategy stays)",
    "removeSymbolChange": "answers the removed row",
    "deleteIndexHistoryDay": "answers what the index history still holds, the CLI prints it",
}

#: Fields that match ``_MONEY`` by name only, and what they hold instead of an
#: amount. A field that holds money never goes here: it names its currency.
NOT_MONEY: dict[tuple[str, str], str] = {
    ("AlgoInfo", "cost_assumption"): "spread and impact factors",
    ("AssetClassCosts", "fee_min_share"): "a share of the trade",
    ("AssetClassCosts", "us_sell_fees"): "a switch",
    ("BacktestRequest", "cost_model"): "a preset name or cost settings",
    ("BenchRowView", "p_value"): "a probability",
    ("BorrowCheckSettings", "max_borrow_fee"): "a yearly rate",
    ("BorrowSettings", "fee_rate_annual"): "a yearly rate per asset class",
    ("BorrowSettings", "hard_fee_rate_annual"): "a yearly rate",
    ("ChoiceOption", "value"): "the text of a choice",
    ("ComparePoint", "value"): "an index of 100, a drawdown or a Sharpe ratio",
    ("ConstructionKnobView", "value"): "a constructor setting",
    ("DraftBacktestRequest", "cost_model"): "a preset name or cost settings",
    ("DraftLabRunRequest", "cost_model"): "a preset name or cost settings",
    ("FactorValue", "value"): "a factor's score",
    ("FailingCheck", "value"): "the measured figure of a check, a ratio or a count",
    ("GateCheckView", "value"): "the measured figure of a check, worded in detail",
    ("GoLiveCheckView", "value"): "the measured figure of a check, a ratio or a count",
    ("InstrumentOverview", "next_dividend"): "an event object with its own currency",
    ("LabRunRequest", "cost_model"): "a preset name or cost settings",
    ("LimitLineView", "value"): "a setting of any kind, worded in label",
    ("McptOptions", "max_p_value"): "a probability",
    ("MonthlyReturn", "value"): "a return",
    ("OptionMarginSettings", "cash_buffer"): "a share of the book",
    ("PathItemView", "value"): "the measured figure of a step, worded in detail",
    ("PeriodBenchmarkView", "value"): "a return",
    ("ReturnFigure", "value"): "a return",
    ("RiskPolicy", "cash_buffer_fraction"): "a share of the book",
    ("RuleSettings", "live_notional_caps"): "a settings object",
    ("ShortOptionGuardSettings", "cash_secured"): "a switch",
    ("SqueezeGuardSettings", "max_borrow_fee"): "a yearly rate",
    ("StreamStatusView", "intraday_pnl"): "a status object",
    ("SwapCheckView", "value"): "the measured figure of a check, a ratio or a count",
    ("SweepRequest", "cost_model"): "a preset name or cost settings",
    ("SystemSettingChange", "value"): "a setting of any kind",
    ("SystemSettingView", "value"): "a setting of any kind, worded in help",
    ("TradeStatsView", "cost_drag_annual"): "a share of the book per year",
}

_MONEY = re.compile(
    r"(^|_)(cash|equity|pnl|nav|notional|market_value|value|cost|proceeds|fee|fees|gain|gains"
    r"|dividend|amount|balance)($|_)"
)
#: Endings that make a money word a ratio, a time or a count.
_NEVER_MONEY = ("_bps", "_pct", "_at", "_weight_after")


@cache
def _spec() -> dict[str, Any]:
    return json.loads(render_openapi())


def _schemas() -> dict[str, Any]:
    return _spec()["components"]["schemas"]


def _camel_models() -> set[str]:
    """Schemas of the assistant chat views, camelCase on the wire like the
    AG-UI events they sit next to (``stonks.app.assistant_views``), and the
    schedule of a task, which the assistant's own package defines."""
    names: set[str] = set()
    todo = [*Camel.__subclasses__(), _Schedule]
    while todo:
        cls = todo.pop()
        names.add(cls.__name__)
        todo.extend(cls.__subclasses__())
    return names


def _base_name(schema: str) -> str:
    return schema.removesuffix("-Input").removesuffix("-Output")


def test_every_field_name_is_snake_case():
    camel = _camel_models()
    loose = [
        (name, prop)
        for name, schema in _schemas().items()
        for prop in (schema.get("properties") or {})
        if not _SNAKE.match(prop)
        and _base_name(name) not in camel
        and (_base_name(name), prop) not in STANDARD_NAMES
    ]
    assert loose == [], "use snake_case domain terms in schemas"


def test_no_field_is_a_vendor_name():
    found = [
        (name, prop, VENDOR_FIELDS[prop])
        for name, schema in _schemas().items()
        for prop in (schema.get("properties") or {})
        if prop in VENDOR_FIELDS
    ]
    assert found == [], "rename vendor fields to the domain term"


def test_the_camel_and_standard_exceptions_are_real():
    schemas = {_base_name(n) for n in _schemas()}
    assert len(_camel_models() & schemas) > 10
    for name, prop in STANDARD_NAMES:
        assert prop in _schemas()[name]["properties"], (name, prop)


def _resolve(node: Any) -> Any:
    if isinstance(node, dict) and str(node.get("$ref", "")).startswith(_REF):
        return _schemas()[node["$ref"][len(_REF) :]]
    return node


def _props(node: Any) -> dict[str, Any]:
    node = _resolve(node)
    if not isinstance(node, dict):
        return {}
    out = dict(node.get("properties") or {})
    for key in ("anyOf", "oneOf", "allOf"):
        for part in node.get(key) or []:
            out.update(_props(part))
    return out


def _states_as_of(schema: Any, depth: int = 2) -> bool:
    """``as_of`` on the answer, on a nested object or on its items."""
    props = _props(schema)
    if "as_of" in props:
        return True
    if depth == 0:
        return False
    for prop in props.values():
        prop = _resolve(prop)
        items = prop.get("items") if isinstance(prop, dict) else None
        if _states_as_of(items if items is not None else prop, depth - 1):
            return True
    return False


def _as_of_reads() -> list[tuple[str, str, Any]]:
    out = []
    for path, item in _spec()["paths"].items():
        for method, op in item.items():
            if not isinstance(op, dict):
                continue
            if "as_of" not in {p.get("name") for p in op.get("parameters", [])}:
                continue
            content = op.get("responses", {}).get("200", {}).get("content", {})
            out.append((method, path, content.get("application/json", {}).get("schema")))
    return out


def test_a_read_that_takes_as_of_says_which_as_of_it_used():
    reads = _as_of_reads()
    assert len(reads) >= 5
    silent = [
        (method, path)
        for method, path, schema in reads
        if (method, path) not in AS_OF_IN_FILE_NAME and not _states_as_of(schema)
    ]
    assert silent == [], "add as_of to the answer of these reads"


def test_the_file_exceptions_take_as_of():
    reads = {(m, p) for m, p, _ in _as_of_reads()}
    assert reads >= AS_OF_IN_FILE_NAME


def _money_fields() -> set[tuple[str, str]]:
    return {
        (_base_name(name), prop)
        for name, schema in _schemas().items()
        for prop in (schema.get("properties") or {})
        if _MONEY.search(prop) and not prop.endswith(_NEVER_MONEY)
    }


def _names_its_currency(schema: dict[str, Any], prop: str) -> bool:
    """A currency field in the schema, or the field's own description says
    which currency the amount is in."""
    props = schema["properties"]
    if any("currency" in p for p in props):
        return True
    said = str(props[prop].get("description", "")).lower()
    return "currency" in said or "dollars" in said


def test_every_money_field_names_its_currency():
    fields = _money_fields()
    silent = sorted(
        (_base_name(name), prop)
        for name, schema in _schemas().items()
        for prop in (schema.get("properties") or {})
        if (_base_name(name), prop) in fields
        and (_base_name(name), prop) not in NOT_MONEY
        and not _names_its_currency(schema, prop)
    )
    assert silent == [], (
        "add a currency field, or say in the field's description which currency it is in "
        "(for example the base_currency of the answer)"
    )


def test_the_fields_that_are_not_money_are_real():
    stale = sorted(set(NOT_MONEY) - _money_fields())
    assert stale == [], "remove these from NOT_MONEY: they are gone"


def _deletes() -> dict[str, list[str]]:
    """operationId of every DELETE route to its 2xx status codes."""
    out: dict[str, list[str]] = {}
    for ops in _spec()["paths"].values():
        op = ops.get("delete")
        if op is not None:
            out[op["operationId"]] = sorted(c for c in op["responses"] if c.startswith("2"))
    return out


def test_a_delete_answers_204():
    wrong = sorted(
        f"{op} answers {codes}"
        for op, codes in _deletes().items()
        if codes != ["204"] and op not in DELETES_WITH_A_BODY
    )
    assert wrong == [], "a delete answers 204 with no body (REQ-API-WRITE-8)"


def test_the_deletes_with_a_body_are_real():
    deletes = _deletes()
    stale = sorted(op for op in DELETES_WITH_A_BODY if deletes.get(op, ["204"]) == ["204"])
    assert stale == [], "remove these from DELETES_WITH_A_BODY: they answer 204 or are gone"


def test_the_portfolio_and_universe_deletes_answer_204():
    deletes = _deletes()
    assert deletes["closePortfolio"] == ["204"]
    assert deletes["deleteUniverse"] == ["204"]


def _array_items_ref(node: Any) -> str | None:
    node = node or {}
    if node.get("type") != "array":
        return None
    ref = str((node.get("items") or {}).get("$ref", ""))
    return ref[len(_REF) :] if ref.startswith(_REF) else None


def _bulk_schemas() -> dict[str, dict[str, Any]]:
    """Schemas that answer a bulk action: a ``failed`` list next to ``ok``."""
    return {
        name: schema["properties"]
        for name, schema in _schemas().items()
        if "failed" in (schema.get("properties") or {})
        and _array_items_ref(schema["properties"]["failed"]) is not None
    }


def test_a_bulk_answer_lists_ok_items_and_failed_items_with_a_reason():
    wrong = sorted(
        name
        for name, props in _bulk_schemas().items()
        if _array_items_ref(props["failed"]) != "BulkFailure"
        or (props.get("ok") or {}).get("type") != "array"
    )
    assert wrong == [], "a bulk answer is ok: [...] and failed: [BulkFailure] (REQ-API-ERR-10)"
    failure = _schemas()["BulkFailure"]
    assert set(failure["required"]) == {"id", "reason"}


def test_sync_all_connections_answers_the_bulk_shape():
    op = _spec()["paths"]["/api/connections/sync"]["post"]
    assert op["operationId"] == "syncAllConnections"
    ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref[len(_REF) :] in _bulk_schemas()
