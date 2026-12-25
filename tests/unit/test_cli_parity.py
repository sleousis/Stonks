"""Every command that changes data names the route for the same service call,
and one page lists both directions (REQ-API-CLI-12)."""

from __future__ import annotations

import pytest

from tools import cli_parity


def test_every_command_is_in_exactly_one_group():
    groups = [set(cli_parity.ROUTES), set(cli_parity.SHELL_ONLY), set(cli_parity.READS)]
    listed = [name for group in groups for name in group]
    assert sorted(listed) == sorted(cli_parity.commands())


def test_every_named_route_is_in_the_contract():
    routes = set(cli_parity.write_routes())
    named = {route for routes_ in cli_parity.ROUTES.values() for route in routes_}
    assert named <= routes


def test_a_shell_only_command_says_why():
    assert all(why.endswith(".") and len(why) > 10 for why in cli_parity.SHELL_ONLY.values())


def test_a_command_the_app_does_while_it_holds_the_lake_names_that_route():
    """The routes the CLI really calls (REQ-API-CLI-10) are the ones named."""
    import re

    from tests.unit.test_cli_app_writes import FORWARDED

    named = sorted(cli_parity.ROUTES, key=len, reverse=True)
    for line, asked in FORWARDED:
        command = next(c for c in named if line == c or line.startswith(f"{c} "))
        patterns = [
            re.escape(route).replace(r"\{", "{").replace(r"\}", "}")
            for route in cli_parity.ROUTES[command]
        ]
        patterns = [re.sub(r"{\w+}", "[^/]+", p) for p in patterns]
        assert any(
            re.fullmatch(p.replace(r"\ ", " "), f"{method} {path}")
            for p in patterns
            for method, path, _ in asked
        ), line


def test_the_page_lists_every_write_route_and_is_current():
    routes = cli_parity.write_routes()
    page = cli_parity.PAGE.read_text(encoding="utf-8")
    assert page == cli_parity.render(routes), "run `uv run python -m tools.cli_parity --write`"
    assert all(f"| `{route}` |" in page for route in routes)


def test_an_old_page_fails_the_check(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli_parity, "PAGE", tmp_path / "cli-parity.md")
    assert cli_parity.main([]) == 1
    assert cli_parity.main(["--write"]) == 0
    assert cli_parity.main([]) == 0


@pytest.mark.parametrize("command", ["ingest prices", "orders place"])
def test_the_page_names_the_command_next_to_its_route(command):
    page = cli_parity.PAGE.read_text(encoding="utf-8")
    route = cli_parity.ROUTES[command][0]
    row = next(line for line in page.splitlines() if line.startswith(f"| `{route}`"))
    assert f"`stonks {command}`" in row
