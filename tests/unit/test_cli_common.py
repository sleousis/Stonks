"""The shared CLI bootstrap, error mapper and option parsers (``stonks.cli_common``).

The first half pins what every ``cli_*`` module did before it moved onto
``cli_common``: how each one builds its service and which errors become a
usage error with which text. The second half tests the shared helpers."""

from __future__ import annotations

import importlib
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest
import typer
from pydantic import BaseModel, field_validator
from pydantic import ValidationError as PydanticValidationError

from stonks.app.errors import AppError, NotFoundError
from stonks.auth.errors import PermissionDenied

# ---- fakes ---------------------------------------------------------------------------


class _Store:
    def __init__(self, log: list[str], name: str) -> None:
        self._log = log
        self._name = name

    def migrate(self) -> None:
        self._log.append(self._name)


class FakeContext:
    """Stands in for ``AppContext``: records which stores were migrated."""

    instances: list[FakeContext] = []

    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.migrated: list[str] = []
        FakeContext.instances.append(self)

    @contextmanager
    def state(self) -> Any:
        yield _Store(self.migrated, "state")

    @contextmanager
    def lake(self) -> Any:
        yield _Store(self.migrated, "lake")


class FakeService:
    def __init__(self, context: Any, **kwargs: Any) -> None:
        self.context = context
        self.kwargs = kwargs


_SETTINGS = object()


@pytest.fixture
def fake_context(monkeypatch: pytest.MonkeyPatch) -> type[FakeContext]:
    import stonks.app.context
    import stonks.cli

    FakeContext.instances = []
    monkeypatch.setattr(stonks.app.context, "AppContext", FakeContext)
    monkeypatch.setattr(stonks.cli, "_settings", lambda: _SETTINGS)
    return FakeContext


class _Model(BaseModel):
    amount: float

    @field_validator("amount")
    @classmethod
    def _positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("amount must be positive")
        return value


def _pydantic_error() -> PydanticValidationError:
    try:
        _Model(amount=-1)
    except PydanticValidationError as exc:
        return exc
    raise AssertionError("expected a validation error")


def _raise(exc: BaseException) -> Any:
    def fn() -> Any:
        raise exc

    return fn


# ---- characterization: each module's bootstrap ---------------------------------------

# (module, bootstrap function, service module, service class, returns (context, service),
#  stores migrated)
_BOOTSTRAPS = [
    ("cli_calendars", "_service", "stonks.app.calendars", "CalendarService", True, ["state"]),
    ("cli_cash_flows", "_service", "stonks.app.cash_flows", "CashFlowService", True, ["state"]),
    ("cli_execution", "_service", "stonks.app.planner", "ExecutionService", True, ["state"]),
    ("cli_factors", "_service", "stonks.app.factors", "FactorService", False, []),
    ("cli_journal", "_service", "stonks.app.journal", "JournalService", True, ["state"]),
    ("cli_lab_verify", "_service", "stonks.app.lab_verify", "LabVerifyService", False, ["state"]),
    ("cli_live", "_service", "stonks.app.live", "LiveService", False, ["state"]),
    (
        "cli_model_versions",
        "_service",
        "stonks.app.model_versions",
        "ModelVersionService",
        False,
        ["state"],
    ),
    (
        "cli_orders",
        "_service",
        "stonks.app.manual_orders",
        "ManualOrdersService",
        True,
        ["state", "lake"],
    ),
    (
        "cli_price_alerts",
        "_service",
        "stonks.app.price_alerts",
        "PriceAlertService",
        True,
        ["state"],
    ),
    ("cli_screener", "_alerts", "stonks.app.screen_alerts", "ScreenAlertService", True, ["state"]),
    (
        "cli_settings",
        "_service",
        "stonks.app.system_settings",
        "SystemSettingsService",
        False,
        ["state"],
    ),
    (
        "cli_statement_imports",
        "_service",
        "stonks.app.statement_imports",
        "StatementImportService",
        True,
        ["state"],
    ),
    ("cli_tca", "_service", "stonks.app.tca", "TcaService", True, ["state"]),
    ("cli_tickets", "_service", "stonks.app.tickets", "TicketService", True, ["state"]),
]


@pytest.mark.parametrize(
    ("module", "func", "service_module", "service_class", "pair", "migrated"),
    _BOOTSTRAPS,
    ids=[f"{row[0]}.{row[1]}" for row in _BOOTSTRAPS],
)
def test_module_bootstrap_builds_its_service(
    fake_context: type[FakeContext],
    monkeypatch: pytest.MonkeyPatch,
    module: str,
    func: str,
    service_module: str,
    service_class: str,
    pair: bool,
    migrated: list[str],
) -> None:
    monkeypatch.setattr(importlib.import_module(service_module), service_class, FakeService)
    if module == "cli_lab_verify":
        import stonks.app.lab

        monkeypatch.setattr(stonks.app.lab, "lab_objectives", lambda: "objectives")
    out = getattr(importlib.import_module(f"stonks.{module}"), func)()
    (context,) = fake_context.instances
    assert context.settings is _SETTINGS
    assert context.migrated == migrated
    svc = out[1] if pair else out
    if pair:
        assert out[0] is context
    assert isinstance(svc, FakeService)
    assert svc.context is context
    if module == "cli_lab_verify":
        assert svc.kwargs == {"objectives": "objectives"}


def test_data_rules_context_does_not_migrate(fake_context: type[FakeContext]) -> None:
    from stonks.cli_data_rules import _context

    context = _context()
    assert isinstance(context, FakeContext)
    assert context.migrated == []


def test_starter_service_uses_the_given_settings(
    fake_context: type[FakeContext], monkeypatch: pytest.MonkeyPatch
) -> None:
    import stonks.app.starter
    from stonks.cli_starter import _service

    monkeypatch.setattr(stonks.app.starter, "StarterService", FakeService)
    given = object()
    svc = _service(given)
    assert svc.context.settings is given
    assert svc.context.migrated == ["state"]


# ---- characterization: each module's error mapper ------------------------------------

# every mapper turns an AppError and a PermissionDenied into a usage error with its text
_MAPPERS = [
    ("cli_calendars", "call"),
    ("cli_cash_flows", "call"),
    ("cli_execution", "call"),
    ("cli_factors", "call"),
    ("cli_orders", "_call"),
    ("cli_price_alerts", "call"),
    ("cli_settings", "call"),
    ("cli_tca", "_call"),
    ("cli_tickets", "call"),
]
# the mappers that already caught a bare ValueError
_VALUE_ERROR_MAPPERS = [
    ("cli_cash_flows", "call"),
    ("cli_execution", "call"),
    ("cli_orders", "_call"),
    ("cli_price_alerts", "call"),
    ("cli_settings", "call"),
    ("cli_tickets", "call"),
]


def _mapper(module: str, name: str) -> Any:
    return getattr(importlib.import_module(f"stonks.{module}"), name)


@pytest.mark.parametrize(("module", "name"), _MAPPERS)
@pytest.mark.parametrize(
    "exc", [NotFoundError("no such thing"), PermissionDenied("no such thing")], ids=str
)
def test_module_mapper_turns_service_errors_into_usage_errors(
    module: str, name: str, exc: Exception
) -> None:
    with pytest.raises(typer.BadParameter) as raised:
        _mapper(module, name)(_raise(exc))
    assert raised.value.message == str(exc)
    assert raised.value.__suppress_context__


@pytest.mark.parametrize(("module", "name"), _MAPPERS)
def test_module_mapper_passes_the_result_through(module: str, name: str) -> None:
    assert _mapper(module, name)(lambda: 42) == 42


@pytest.mark.parametrize(("module", "name"), _VALUE_ERROR_MAPPERS)
def test_module_mapper_keeps_value_error_text(module: str, name: str) -> None:
    with pytest.raises(typer.BadParameter) as raised:
        _mapper(module, name)(_raise(ValueError("bad amount")))
    assert raised.value.message == "bad amount"


@pytest.mark.parametrize(("module", "name"), [("cli_calendars", "call"), ("cli_factors", "call")])
def test_module_mapper_shows_the_first_pydantic_message(module: str, name: str) -> None:
    with pytest.raises(typer.BadParameter) as raised:
        _mapper(module, name)(_raise(_pydantic_error()))
    assert raised.value.message == "Value error, amount must be positive"


def test_tca_mapper_is_the_one_tax_reuses() -> None:
    from stonks.cli_tax import _call

    with pytest.raises(typer.BadParameter) as raised:
        _call(_raise(AppError("closed year")))
    assert raised.value.message == "closed year"


# ---- characterization: day and list parsers ------------------------------------------


@pytest.mark.parametrize("parse", ["stonks.cli_tca:_day", "stonks.cli_common:parse_day"])
def test_optional_day_parsers(parse: str) -> None:
    module, name = parse.split(":")
    fn = getattr(importlib.import_module(module), name)
    assert fn(None, "--since") is None
    assert fn("2026-03-02", "--since") == date(2026, 3, 2)
    with pytest.raises(typer.BadParameter) as raised:
        fn("nope", "--since")
    assert raised.value.message == "expected YYYY-MM-DD"
    assert raised.value.param_hint == "--since"


# ---- the shared helpers --------------------------------------------------------------


def test_call_passes_the_result_through() -> None:
    from stonks.cli_common import call

    assert call(lambda: "ok") == "ok"


@pytest.mark.parametrize(
    ("exc", "text"),
    [
        (NotFoundError("strategy x not found"), "strategy x not found"),
        (PermissionDenied("not yours"), "forbidden: not yours"),
        (ValueError("bad amount"), "bad amount"),
    ],
    ids=["app-error", "permission-denied", "value-error"],
)
def test_call_maps_errors_to_usage_errors(exc: Exception, text: str) -> None:
    from stonks.cli_common import call

    with pytest.raises(typer.BadParameter) as raised:
        call(_raise(exc))
    assert raised.value.message == text
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__


def test_call_shows_the_first_pydantic_message() -> None:
    from stonks.cli_common import call

    with pytest.raises(typer.BadParameter) as raised:
        call(_raise(_pydantic_error()))
    assert raised.value.message == "Value error, amount must be positive"


def test_call_lets_other_errors_through() -> None:
    from stonks.cli_common import call

    with pytest.raises(KeyError):
        call(_raise(KeyError("boom")))


def test_parse_day() -> None:
    from stonks.cli_common import parse_day

    assert parse_day(None, "--as-of") is None
    assert parse_day("2026-12-12", "--as-of") == date(2026, 12, 12)
    with pytest.raises(typer.BadParameter) as raised:
        parse_day("12/12/2026", "--as-of")
    assert raised.value.message == "expected YYYY-MM-DD"
    assert raised.value.param_hint == "--as-of"


def test_require_day() -> None:
    from stonks.cli_common import require_day

    assert require_day("2026-01-31", "--start") == date(2026, 1, 31)
    with pytest.raises(typer.BadParameter) as raised:
        require_day("2026-02-31", "--start")
    assert raised.value.message == "expected YYYY-MM-DD"
    assert raised.value.param_hint == "--start"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, []),
        ("", []),
        ("AAPL.US", ["AAPL.US"]),
        (" AAPL.US , MSFT.US,,", ["AAPL.US", "MSFT.US"]),
        (" , ", []),
    ],
)
def test_split_csv(raw: str | None, expected: list[str]) -> None:
    from stonks.cli_common import split_csv

    assert split_csv(raw) == expected


def test_shell_context_migrates_state_by_default(fake_context: type[FakeContext]) -> None:
    from stonks.cli_common import shell_context

    context = shell_context()
    assert isinstance(context, FakeContext)
    assert context.settings is _SETTINGS
    assert context.migrated == ["state"]


@pytest.mark.parametrize(
    ("state", "lake", "migrated"),
    [(False, False, []), (True, True, ["state", "lake"]), (False, True, ["lake"])],
)
def test_shell_context_migrate_flags(
    fake_context: type[FakeContext], state: bool, lake: bool, migrated: list[str]
) -> None:
    from stonks.cli_common import shell_context

    context = shell_context(migrate_state=state, migrate_lake=lake)
    assert context.migrated == migrated


def test_shell_context_takes_given_settings(fake_context: type[FakeContext]) -> None:
    from stonks.cli_common import shell_context

    given = object()
    assert shell_context(settings=given).settings is given


def test_service_builds_the_service_on_the_context(fake_context: type[FakeContext]) -> None:
    from stonks.cli_common import service

    context, svc = service(FakeService)
    assert isinstance(svc, FakeService)
    assert svc.context is context
    assert context.migrated == ["state"]


def test_service_passes_the_migrate_flags(fake_context: type[FakeContext]) -> None:
    from stonks.cli_common import service

    context, _ = service(FakeService, migrate_state=False, migrate_lake=True)
    assert context.migrated == ["lake"]


def test_service_against_a_real_data_dir(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No fakes: the state file is created and migrated under the data dir."""
    from stonks.cli_common import service

    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path))
    context, svc = service(lambda ctx: ctx.settings.state.path)
    assert svc == context.settings.state.path
    assert svc.exists()
    with context.state() as state:
        assert state.sql("SELECT COUNT(*) AS n FROM strategies")[0]["n"] == 0


# ---- end to end: a bad date is a usage error, not a traceback ------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["options", "chain", "AAPL.US", "--as-of", "nope"],
        ["options", "ingest", "--underlyings", "AAPL.US", "--since", "nope"],
        [
            "options",
            "backtest",
            "covered_call",
            "--underlyings",
            "AAPL.US",
            "--start",
            "2026-01-01",
            "--end",
            "nope",
        ],
        ["registry", "retrain", "--as-of", "nope"],
    ],
    ids=["options-chain", "options-ingest", "options-backtest", "registry-retrain"],
)
def test_bad_dates_are_usage_errors(tmp_path, monkeypatch: pytest.MonkeyPatch, args) -> None:
    from typer.testing import CliRunner

    from stonks.cli import app

    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "200")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 2, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    assert "YYYY-MM-DD" in result.output


# ---- characterization: the manual orders mapper with its real-money retry ------------


def _live_refusal() -> PermissionDenied:
    from stonks.app.manual_orders import LIVE_PHRASE

    return PermissionDenied(f"real money: type {LIVE_PHRASE}")


def test_orders_mapper_retries_after_the_typed_phrase(monkeypatch: pytest.MonkeyPatch) -> None:
    from stonks.app.manual_orders import LIVE_PHRASE
    from stonks.cli_orders import _call

    monkeypatch.setattr("stonks.cli_common.interactive", lambda: True)
    monkeypatch.setattr(typer, "prompt", lambda text, **_: LIVE_PHRASE)
    assert _call(_raise(_live_refusal()), live_retry=lambda: "placed") == "placed"


def test_orders_mapper_refuses_a_wrong_phrase(monkeypatch: pytest.MonkeyPatch) -> None:
    from stonks.cli_orders import _call

    monkeypatch.setattr("stonks.cli_common.interactive", lambda: True)
    monkeypatch.setattr(typer, "prompt", lambda text, **_: "no")
    with pytest.raises(typer.BadParameter) as raised:
        _call(_raise(_live_refusal()), live_retry=lambda: "placed")
    assert raised.value.message == "not confirmed; nothing was placed"


def test_orders_mapper_without_retry_is_a_usage_error() -> None:
    from stonks.cli_orders import _call

    with pytest.raises(typer.BadParameter) as raised:
        _call(_raise(_live_refusal()))
    assert "real money" in raised.value.message


def test_orders_mapper_maps_errors_of_the_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    from stonks.app.manual_orders import LIVE_PHRASE
    from stonks.cli_orders import _call

    monkeypatch.setattr("stonks.cli_common.interactive", lambda: True)
    monkeypatch.setattr(typer, "prompt", lambda text, **_: LIVE_PHRASE)
    with pytest.raises(typer.BadParameter) as raised:
        _call(_raise(_live_refusal()), live_retry=_raise(ValueError("too big")))
    assert raised.value.message == "too big"
