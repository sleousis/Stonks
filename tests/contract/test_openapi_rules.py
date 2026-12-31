"""Rules over the whole REST contract, read from the app's OpenAPI spec.

- Field names are snake_case domain terms, never vendor names
  (REQ-API-CORE-10, CLAUDE.md vendor-agnostic schemas).
- A read that takes ``as_of`` says which ``as_of`` it used (REQ-API-LIST-6).
- A schema with money in it names its currency; the known gaps may only
  shrink (REQ-API-CORE-14).
- A delete answers 204 with no body; the few that answer what they did
  are listed with the reason (REQ-API-WRITE-8).
- A route that acts on many items answers ``ok`` and ``failed`` lists, each
  failure a ``BulkFailure`` with a plain reason (REQ-API-ERR-10).
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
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

BASELINE = Path(__file__).with_name("money_without_currency.json")
_MONEY = re.compile(
    r"(^|_)(cash|equity|pnl|nav|notional|market_value|value|cost|proceeds|fee|fees|gain|gains"
    r"|dividend|amount|balance)($|_)"
)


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


def _money_without_currency() -> set[str]:
    out = set()
    for name, schema in _schemas().items():
        props = schema.get("properties") or {}
        if any(_MONEY.search(p) for p in props) and not any("currency" in p for p in props):
            out.add(name)
    return out


def test_new_money_schemas_name_their_currency():
    known = set(json.loads(BASELINE.read_text(encoding="utf-8")))
    new = sorted(_money_without_currency() - known)
    assert new == [], (
        "a schema with money fields needs a currency field (or base_currency): "
        "add one, do not grow the baseline"
    )


def test_the_money_baseline_only_shrinks():
    known = set(json.loads(BASELINE.read_text(encoding="utf-8")))
    fixed = sorted(known - _money_without_currency())
    assert fixed == [], f"remove these from {BASELINE.name}: they name a currency now or are gone"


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
