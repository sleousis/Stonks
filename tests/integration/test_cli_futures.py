"""``stonks futures``: contracts and prices from a file, a paper book, the
position and the roll (REQ-LEAD-FUT-4)."""

from __future__ import annotations

import json
from datetime import timedelta

from stonks.cli import app
from stonks.core.clock import SYSTEM_CLOCK
from tests.integration.test_cli_screener import runner, workdir  # noqa: F401


def test_from_files_to_a_held_contract(runner, workdir, tmp_path):  # noqa: F811
    today = SYSTEM_CLOCK.now().date()
    last = today + timedelta(days=60)
    terms = tmp_path / "contracts.csv"
    terms.write_text(
        "symbol,root,multiplier,tick_size,currency,session,first_notice,last_trade,"
        f"settlement,initial_margin\nMESX,MES,5,0.25,USD,CMES,{last},{last},cash,2500\n"
    )
    prices = tmp_path / "prices.csv"
    prices.write_text(f"symbol,day,close\nMESX,{today},5000\n")

    def run(*args):
        out = runner.invoke(app, ["futures", *args])
        assert out.exit_code == 0, out.output
        return out.output

    assert "stored contracts: 1" in run("import-contracts", str(terms))
    assert "stored prices: 1" in run("import-prices", str(prices))
    assert "MESX" in run("contracts")
    book = ("--portfolio", "pf_default")
    run("open", *book, "--cash", "100000")
    run("hold", "MESX", "--weight", "0.5", *book)
    assert "books 1" in run("run")
    view = json.loads(run("show", *book, "--json"))
    assert view["positions"][0]["quantity"] == 2
    bad = tmp_path / "bad.csv"
    bad.write_text("symbol,day,close\nMESX,soon,1\n")
    assert runner.invoke(app, ["futures", "import-prices", str(bad)]).exit_code == 2
