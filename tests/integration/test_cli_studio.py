"""``stonks studio tradingview``: the script on standard output or in a file,
the notes on standard error (REQ-FLOW-SHARE-4, -6)."""

from __future__ import annotations

import copy
import json

import pytest
from typer.testing import CliRunner

from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.app.studio import DraftCreate, studio_service
from stonks.cli import _settings, app
from tests.integration.app.test_studio import TREND
from tests.integration.test_cli_lab import lab_env  # noqa: F401


@pytest.fixture
def draft(lab_env):  # noqa: F811
    def make(**changes) -> str:
        context = AppContext(_settings())
        with context.state() as state:
            state.migrate()
        services = Services.create(context)
        spec = copy.deepcopy(TREND) | changes
        try:
            body = DraftCreate(name="Trend", spec=spec)
            return studio_service(services).create_draft(body).id
        finally:
            services.shutdown()

    return make


def _run(*args: str):
    return CliRunner().invoke(app, ["studio", "tradingview", *args], env={"COLUMNS": "200"})


def test_the_script_alone_goes_to_standard_output(draft):
    r = _run(draft())
    assert r.exit_code == 0, r.output
    assert r.stdout.startswith("//@version=6\n") and r.stdout.endswith("\n")
    assert "Not in the script:" in r.stderr and "Choosing between stocks" in r.stderr


def test_it_writes_a_file(draft, tmp_path):
    out = tmp_path / "rules.pine"
    r = _run(draft(), "--out", str(out))
    assert r.exit_code == 0, r.output
    assert out.read_bytes().startswith(b"//@version=6\n")
    assert _run(draft(), "--out", str(tmp_path / "no" / "x.pine")).exit_code == 2


def test_json_and_a_file_give_both(draft, tmp_path):
    """``--out`` is never ignored in silence."""
    out = tmp_path / "rules.pine"
    r = _run(draft(), "--json", "--out", str(out))
    assert r.exit_code == 0, r.output
    assert out.read_text(encoding="utf-8") == json.loads(r.stdout)["script"]


def test_a_refusal_exits_with_1_and_the_reason(draft):
    roe = {"id": "roe", "kind": "roe"}
    entry = copy.deepcopy(TREND["entry"]) | {"right": {"type": "indicator", "id": "roe"}}
    item = draft(indicators=[*TREND["indicators"], roe], entry=entry)
    r = _run(item)
    assert r.exit_code == 1 and r.stdout == ""
    assert "company's reports" in r.stderr
    r = _run(item, "--json")
    assert r.exit_code == 1 and json.loads(r.stdout)["script"] is None


def test_an_unknown_id_is_a_usage_error(draft):
    draft()
    r = _run("nope")
    assert r.exit_code == 2 and "no draft or strategy" in r.stderr
