"""What the data source cases share: the modes, an offline HTTP session and
the arguments a source is asked with."""

from __future__ import annotations

import importlib
import inspect
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, get_args, get_origin, get_type_hints

import pandas as pd
import requests
from pydantic import BaseModel

from stonks.core.discovery import discover_classes
from stonks.core.interval import Interval
from stonks.ingest.filing_schemas import CorporateFilingRow
from stonks.ingest.metadata_bundle import METADATA_PARTS
from stonks.ingest.sources.base import DataSource, UnsupportedCapabilityError

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

#: ``recorded``: the vendor's real answers. ``empty``: a well-formed answer
#: with nothing in it. ``down``: no connection. ``garbage``: a web page
#: where data was expected, with status 200. ``refusal``: a JSON object that
#: only says what went wrong, with status 200.
Mode = Literal["recorded", "empty", "down", "garbage", "refusal"]

PAGE = "<!DOCTYPE html><html><body>We are down for maintenance</body></html>"
REFUSAL = '{"error": "Something went wrong"}'

#: The arguments each method is asked with, by parameter name.
DEFAULTS: dict[str, Any] = {
    "ticker": "AAPL.US",
    "fund": "SPY.US",
    "underlying": "AAPL.US",
    "exchange": "US",
    "since": date(2020, 8, 25),
    "until": date(2020, 9, 3),
    "start": date(2024, 1, 1),
    "end": date(2024, 1, 31),
    "day": date(2020, 8, 28),
    "as_of": date(2024, 1, 31),
    "interval": Interval.HOUR_1,
    "country_iso": "USA",
    "indicator": "real_gdp_total",
    "chain": "ethereum",
    "base": "EUR",
    "quote": "USD",
    "market": "usa",
    "filer_cik": "1067983",
    "index_code": "GSPC",
    "curve": "par_nominal",
    "year": 2024,
    "offset": 0,
    "limit": 1000,
    "parts": frozenset({*METADATA_PARTS, "statements", "fund_holdings"}),
    "tickers": None,
    "countries": None,
    "forms": None,
    "filing": CorporateFilingRow(
        accession_number="0000320193-26-000001",
        ticker="AAPL.US",
        issuer_cik="0000320193",
        form="10-K",
        filing_date=date(2026, 1, 30),
        known_at=datetime(2026, 1, 30, 21),
        url="https://www.sec.gov/Archives/edgar/data/320193/000032019326000001/a10-k.htm",
    ),
}


def source_classes() -> dict[str, type[DataSource]]:
    """``source_id -> class`` of every source in ``stonks.ingest.sources``."""
    return discover_classes("stonks.ingest.sources", DataSource, "source_id")


def case_for(source_id: str) -> Any:
    name = f"tests.contract.sources.{source_id}"
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name != name:
            raise
        raise AssertionError(
            f"the {source_id} source has no recorded case: add {name.replace('.', '/')}.py "
            "(see tests/contract/sources/__init__.py)"
        ) from None


def capabilities() -> list[str]:
    """Every method of the seam that fetches or lists something."""
    return sorted(
        name
        for name, member in inspect.getmembers(DataSource, callable)
        if name.startswith(("fetch_", "list_"))
    )


def overridden(source_class: type[DataSource], method: str) -> bool:
    return getattr(source_class, method) is not getattr(DataSource, method)


def arguments(case: Any, method: str) -> dict[str, Any]:
    names = [p for p in inspect.signature(getattr(DataSource, method)).parameters if p != "self"]
    mine = getattr(case, "ARGS", {}).get(method, {})
    unknown = [n for n in names if n not in mine and n not in DEFAULTS]
    assert not unknown, f"{method} takes {unknown}: add a value to DEFAULTS in kit.py"
    return {n: mine.get(n, DEFAULTS.get(n)) for n in names}


def ask(source: DataSource, case: Any, method: str, **changes: Any) -> Any:
    """The answer of ``method``, read to its end (a generator raises late)."""
    answer = getattr(source, method)(**{**arguments(case, method), **changes})
    return answer if _is_single(answer) else list(answer)


def serves(source_id: str, method: str) -> bool:
    """Whether the source gives ``method`` an answer of its own."""
    if not overridden(source_classes()[source_id], method):
        return False
    case = case_for(source_id)
    try:
        ask(case.make("recorded"), case, method)
    except UnsupportedCapabilityError:
        return False
    except Exception:
        return True  # the tests of the method say what went wrong
    return True


def _is_single(answer: Any) -> bool:
    return (
        answer is None or isinstance(answer, BaseModel | str | pd.DataFrame) or is_dataclass(answer)
    )


def rows_of(answer: Any) -> Iterator[Any]:
    """Every row (or plain value) in ``answer``, looking inside bundles."""
    if isinstance(answer, pd.DataFrame):
        yield from answer.to_dict("records")
    elif isinstance(answer, BaseModel):
        yield answer
        for value in vars(answer).values():
            if isinstance(value, list | tuple | BaseModel):
                yield from rows_of(value)
    elif is_dataclass(answer) and not isinstance(answer, type):
        for f in fields(answer):
            if f.name != "failed_parts":
                yield from rows_of(getattr(answer, f.name))
    elif isinstance(answer, list | tuple):
        for item in answer:
            yield from rows_of(item)
    elif answer is not None:
        yield answer


def declared_row(method: str) -> Any:
    """The row type the seam promises (``Iterable[X]`` gives ``X``)."""
    # the seam imports pandas for type checkers only
    hint = get_type_hints(getattr(DataSource, method), localns={"pd": pd})["return"]
    if get_origin(hint) is None:
        return hint
    args = [a for a in get_args(hint) if a is not type(None)]
    return args[0]


def may_be_none(method: str) -> bool:
    """Whether the seam itself says ``None`` when the source lists nothing."""
    hint = get_type_hints(getattr(DataSource, method), localns={"pd": pd})["return"]
    return type(None) in get_args(hint)


# ---- an offline HTTP session --------------------------------------------------------

#: Answers a URL and its parameters: a body, or ``None`` for a 404.
Answers = Callable[[str, Mapping[str, str]], Any]


class Web:
    """A ``requests``-shaped session over recorded answers."""

    def __init__(self, mode: Mode, recorded: Answers, empty: Answers) -> None:
        self.mode = mode
        self._answers = recorded if mode == "recorded" else empty

    def get(self, url: str, params: Any = None, headers: Any = None, timeout: Any = None) -> Any:
        if self.mode == "down":
            raise requests.ConnectionError("connection refused")
        response = requests.Response()
        response.url = url
        response.status_code = 200
        if self.mode in ("garbage", "refusal"):
            body: Any = PAGE if self.mode == "garbage" else REFUSAL
        else:
            body = self._answers(url, {str(k): str(v) for k, v in dict(params or {}).items()})
        if body is None:
            response.status_code, body = 404, "not found"
        if isinstance(body, list | dict):
            body = json.dumps(body)
        response._content = body if isinstance(body, bytes) else str(body).encode()
        response.encoding = "utf-8"
        return response

    def close(self) -> None:
        """Nothing is open."""


def load(*path: str) -> Any:
    return json.loads(FIXTURES.joinpath(*path).read_text(encoding="utf-8"))
