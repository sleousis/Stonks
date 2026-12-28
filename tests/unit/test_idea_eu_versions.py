"""European versions of the built-in ideas (REQ-LEAD-IDEA-4).

An EU retail person may not buy a US fund, which has no key information
document (PRIIPs). Each built-in idea that trades US funds has a second
version with funds an EU retail person can buy, and a person whose
jurisdiction is the EU or the UK is offered that version first."""

from __future__ import annotations

import re

import pytest

from stonks.accounts.rules.eu_uk import EEA
from stonks.ideas import builtin_ideas, eu_funds, load_ideas, offered_ideas
from stonks.lab.catalog import strategy_catalog

_TICKER = re.compile(r"[A-Z0-9]+\.[A-Z]+")


def _names(idea) -> set[str]:
    """Every ticker an idea trades or names in its params."""
    found = set(idea.tickers)
    for value in idea.params.values():
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str):
                found.update(_TICKER.findall(item))
    return found


def _originals():
    return [i for i in builtin_ideas() if i.version_of is None]


def _trades_us_funds(idea) -> bool:
    """A US fund among the names it trades. A fund only read as a market
    filter (``stocks_on_the_move``'s index) is not traded."""
    return bool(_names(idea) & set(eu_funds()))


def test_every_idea_that_trades_us_funds_has_a_european_version():
    us_fund_ideas = [i for i in _originals() if _trades_us_funds(i)]
    assert len(us_fund_ideas) >= 10
    by_id = {i.id: i for i in builtin_ideas()}
    for idea in us_fund_ideas:
        assert idea.eu_version is not None, idea.id
        twin = by_id[idea.eu_version]
        assert twin.version_of == idea.id
        assert twin.strategy == idea.strategy
        assert twin.hypothesis == idea.hypothesis
        assert twin.source == idea.source


def test_an_idea_on_single_us_stocks_has_no_european_version():
    stock_ideas = [i for i in _originals() if i.universe_id is not None]
    assert stock_ideas
    assert all(i.eu_version is None for i in stock_ideas)


@pytest.mark.parametrize(
    "twin", [i for i in builtin_ideas() if i.version_of is not None], ids=lambda i: i.id
)
def test_a_european_version_trades_no_us_fund(twin):
    names = _names(twin)
    assert names, twin.id
    assert not any(n.endswith(".US") for n in names), sorted(names)
    european = {f.ticker for f in eu_funds().values()}
    assert names <= european
    # the strategy takes the swapped names, and every ticker param is set
    cls = strategy_catalog()[twin.strategy]
    instance = cls(dict(twin.params))
    assert not any(isinstance(v, str) and v.endswith(".US") for v in instance.params.values())


def test_every_european_fund_is_domiciled_in_the_eea():
    funds = eu_funds()
    assert len(funds) >= 10
    for us, fund in funds.items():
        assert us.endswith(".US")
        assert re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", fund.isin), fund.isin
        assert fund.isin[:2] in EEA, (us, fund.isin)
        assert fund.ticker.endswith(".XETRA")
        assert fund.name.strip()


@pytest.mark.parametrize("jurisdiction", ["eu", "uk", "cy"])
def test_an_eu_or_uk_person_is_offered_the_european_version_first(jurisdiction):
    offered = offered_ideas(jurisdiction)
    position = {i.id: n for n, i in enumerate(offered)}
    pairs = [(i.id, i.eu_version) for i in offered if i.eu_version]
    assert pairs
    for original, twin in pairs:
        assert position[twin] == position[original] - 1


@pytest.mark.parametrize("jurisdiction", ["us", None])
def test_anyone_else_is_offered_the_us_version_first(jurisdiction):
    offered = offered_ideas(jurisdiction)
    position = {i.id: n for n, i in enumerate(offered)}
    for idea in offered:
        if idea.eu_version:
            assert position[idea.eu_version] == position[idea.id] + 1


def test_offering_keeps_every_idea_once():
    for jurisdiction in ("eu", "us"):
        offered = offered_ideas(jurisdiction)
        assert sorted(i.id for i in offered) == sorted(i.id for i in builtin_ideas())


def test_an_unknown_jurisdiction_is_refused():
    with pytest.raises(ValueError):
        offered_ideas("mars")


def test_a_us_fund_with_no_european_version_is_refused(tmp_path):
    path = tmp_path / "ideas.toml"
    path.write_text(
        """
[eu_funds]
"SPY.US" = { ticker = "SXR8.XETRA", isin = "IE00B5BMR087", name = "S&P 500" }

[[idea]]
id = "mix"
title = "Mix"
strategy = "momentum"
tickers = ["SPY.US", "QQQ.US"]
source = "A source"
fails_in = "A market"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"QQQ\.US"):
        load_ideas(path)


def test_the_list_offers_an_eu_person_the_european_version_first(monkeypatch):
    from typer.testing import CliRunner

    from stonks import cli_ideas

    monkeypatch.setattr(cli_ideas, "_latest_checks", dict)
    eu = CliRunner().invoke(cli_ideas.app, ["list", "--jurisdiction", "eu"]).output
    us = CliRunner().invoke(cli_ideas.app, ["list"]).output
    assert eu.index("hold_the_market_eu ") < eu.index("hold_the_market [")
    assert us.index("hold_the_market [") < us.index("hold_the_market_eu ")
    assert "European version of dual_momentum" in eu
    assert "EXSA.XETRA: Europe only, without Japan and the Pacific" in eu


def test_the_json_list_keeps_the_order_and_carries_the_newest_check(monkeypatch):
    import json
    from datetime import UTC, datetime

    from typer.testing import CliRunner

    from stonks import cli_ideas
    from stonks.ideas.recheck import IdeaCheck

    check = IdeaCheck(
        "hold_the_market_eu",
        datetime(2026, 12, 20, 9, tzinfo=UTC),
        "did_not_hold_up",
        0.05,
        moved=True,
        changes=["it held up, now it does not"],
    )
    monkeypatch.setattr(cli_ideas, "_latest_checks", lambda: {check.idea_id: check})
    out = CliRunner().invoke(cli_ideas.app, ["list", "--jurisdiction", "eu", "--json"])
    rows = json.loads(out.output)
    ids = [r["id"] for r in rows]
    assert ids == [i.id for i in offered_ideas("eu")]
    by_id = {r["id"]: r for r in rows}
    assert by_id["hold_the_market_eu"]["version_of"] == "hold_the_market"
    assert by_id["hold_the_market_eu"]["last_check"] == {
        "checked_on": "2026-12-20",
        "error": None,
        "moved": True,
        "changes": ["it held up, now it does not"],
    }
    assert by_id["hold_the_market"]["last_check"] is None


def test_the_list_refuses_an_unknown_jurisdiction():
    from typer.testing import CliRunner

    from stonks import cli_ideas

    out = CliRunner().invoke(cli_ideas.app, ["list", "--jurisdiction", "mars"])
    assert out.exit_code == 2
