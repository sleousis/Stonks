"""The strategy reference page names every catalog id with a plain sentence,
and names nothing the lab cannot run (REQ-STRAT-CAT-14, P44)."""

from __future__ import annotations

import re
from pathlib import Path

from stonks.lab.catalog import strategy_catalog

DOC = Path(__file__).resolve().parents[2] / "docs" / "strategies" / "README.md"
_ROW = re.compile(r"^\| `([a-z0-9_]+)` \| (.*?) \|$", re.M)


def _catalog_section() -> str:
    """The page from "## Reference" up to the options, which have a catalog
    of their own."""
    text = DOC.read_text(encoding="utf-8")
    start = text.index("\n## Reference")
    end = text.index("\n## Options", start)
    return text[start:end]


def _rows() -> dict[str, str]:
    rows: dict[str, str] = {}
    for ident, sentence in _ROW.findall(_catalog_section()):
        assert ident not in rows, f"{ident} is listed twice on the strategy page"
        rows[ident] = sentence.strip()
    return rows


def test_every_catalog_id_is_on_the_reference_page():
    missing = sorted(set(strategy_catalog()) - set(_rows()))
    assert not missing, f"add these ids to docs/strategies/README.md: {missing}"


def test_the_reference_page_names_only_catalog_ids():
    unknown = sorted(set(_rows()) - set(strategy_catalog()))
    assert not unknown, f"docs/strategies/README.md names ids the lab does not know: {unknown}"


def test_each_id_has_one_plain_sentence():
    for ident, sentence in _rows().items():
        assert sentence, ident
        assert sentence[0].isupper(), (ident, sentence)
        assert sentence.rstrip(")").endswith("."), (ident, sentence)
        assert "—" not in sentence, (ident, sentence)


def test_the_page_states_the_catalog_size():
    text = DOC.read_text(encoding="utf-8")
    match = re.search(r"plus the wrappers, (\d+) in all", text)
    assert match, "the page should say how many strategies the catalog holds"
    assert int(match.group(1)) == len(strategy_catalog())


def test_every_catalog_entry_shows_its_required_history():
    """REQ-STRAT-CAT-16: the bars a strategy needs with its default settings."""
    from stonks.app.catalog import CatalogService, LabCatalogSource
    from stonks.app.studio import RuleStrategySource

    infos = {
        i.name: i for i in CatalogService([LabCatalogSource(), RuleStrategySource()]).strategies()
    }
    assert infos["momentum"].required_history_bars == 148
    assert infos["buy_and_hold"].required_history_bars == 0
    # a wrapper needs what its default inner strategy needs
    assert infos["trailing_stop"].required_history_bars >= 148
    # the Studio rule strategy needs its longest indicator window
    assert infos["rule_based"].required_history_bars > 50
    assert all(i.required_history_bars >= 0 for i in infos.values())


def test_rule_strategy_reports_its_window_as_required_history():
    from stonks.strategies.rule_based import RuleStrategy
    from stonks.strategies.rules.interpreter import window_size

    strategy = RuleStrategy({})
    assert strategy.required_history_bars == window_size(strategy.spec)
