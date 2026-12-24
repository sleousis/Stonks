"""REQ-ACCT-REG-7: the risk notice says in plain words what Stonks is not,
and the console repeats those words before the first follow and the first
real money."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _points() -> list[str]:
    source = (ROOT / "web/src/app/shared/risk-notice.ts").read_text(encoding="utf-8")
    return re.findall(r"msg\('([^']+)'\)", source)


@pytest.mark.parametrize(
    "words",
    [
        "not a broker and not an adviser",
        "Signals and strategies are not advice",
        "Backtest and paper results are hypothetical",
        "Live trading can lose money",
    ],
)
def test_the_notice_says_it_and_the_console_repeats_it(words):
    notice = (ROOT / "config/legal/risk.md").read_text(encoding="utf-8")
    assert words in notice
    assert any(words in point for point in _points())


def test_every_point_of_the_console_is_in_the_notice():
    notice = (ROOT / "config/legal/risk.md").read_text(encoding="utf-8")
    points = _points()
    assert len(points) == 4
    for point in points:
        assert point.rstrip(".") in notice


def test_the_version_in_the_text_is_the_version_people_accept():
    from stonks.signup.settings import SignupSettings

    notice = (ROOT / "config/legal/risk.md").read_text(encoding="utf-8")
    assert f"Version {SignupSettings().risk_version}." in notice
    shipped = (ROOT / "config/default.toml").read_text(encoding="utf-8")
    assert f"risk_version = {SignupSettings().risk_version}\n" in shipped
