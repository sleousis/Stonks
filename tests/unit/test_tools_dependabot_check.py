"""The check that Dependabot stays on (REQ-QUAL-SEC-14). No network."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools.dependabot_check import main

ROOT = Path(__file__).parents[2]


def _gh(alerts, fixes):
    def gh(args):
        if args[0] == "graphql":
            return {"data": {"repository": {"hasVulnerabilityAlertsEnabled": alerts}}}
        return fixes

    return gh


ON = {"enabled": True, "paused": False}


@pytest.mark.parametrize(
    ("alerts", "fixes", "strict", "code"),
    [
        (True, ON, True, 0),
        (False, ON, False, 1),
        (True, {"enabled": False, "paused": False}, False, 1),
        (True, {"enabled": True, "paused": True}, False, 1),
        # The nightly token may not read the second switch.
        (True, None, False, 0),
        (True, None, True, 1),
        (None, None, False, 0),
    ],
)
def test_a_switch_that_is_off_fails(alerts, fixes, strict, code):
    assert main(["--strict"] if strict else [], gh=_gh(alerts, fixes)) == code


def test_updates_stay_weekly_for_every_ecosystem():
    config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    updates = config["updates"]
    assert {"pip", "uv"} & {u["package-ecosystem"] for u in updates}
    assert "npm" in {u["package-ecosystem"] for u in updates}
    assert {u["schedule"]["interval"] for u in updates} == {"weekly"}
