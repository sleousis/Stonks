"""The public status page's Gatus config (deploy/status/gatus.yaml): it
pages only on real outages and says nothing a public page must not."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

CONFIG = Path(__file__).resolve().parents[2] / "deploy" / "status" / "gatus.yaml"
BOARD_URL = "${STONKS_STATUS_APP_URL}${STONKS_STATUS_BOARD_PATH}"


def _config() -> dict[str, Any]:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def _endpoints() -> dict[str, dict[str, Any]]:
    return {e["name"]: e for e in _config()["endpoints"]}


def test_every_board_check_is_off_until_the_status_token_is_set():
    """With no token every board check would get 401 and paint the whole
    public page red: run-gatus.ps1 turns them off instead."""
    board = [e for e in _endpoints().values() if e.get("url") == BOARD_URL]
    assert len(board) > 10
    for endpoint in board:
        assert endpoint.get("enabled") == "${STONKS_STATUS_BOARD_ENABLED}", endpoint["name"]


def test_the_wrapper_sets_the_board_switch_from_the_token():
    script = (CONFIG.parent / "run-gatus.ps1").read_text(encoding="utf-8")
    assert "STONKS_STATUS_BOARD_ENABLED" in script


def test_the_down_alert_waits_and_ignores_halts():
    endpoint = _endpoints()["No part is down"]
    conditions = " ".join(endpoint["conditions"])
    assert "halts" not in conditions
    assert endpoint["alerts"][0]["success-threshold"] >= 5


def test_one_dead_app_sends_few_alerts():
    """The API check covers a dead app: the console and the board route
    do not page on top of it."""
    endpoints = _endpoints()
    assert "alerts" not in endpoints["Health checks"]
    assert "alerts" not in endpoints["Web console"]
    assert "alerts" in endpoints["API"]


def test_every_endpoint_hides_its_address_and_errors():
    for endpoint in _config()["endpoints"]:
        ui = endpoint["ui"]
        for key in ("hide-hostname", "hide-url", "hide-port", "hide-conditions", "hide-errors"):
            assert ui[key] is True, (endpoint["name"], key)


def test_the_public_text_does_not_say_where_the_server_is():
    ui = _config()["ui"]
    text = " ".join(str(ui[k]) for k in ("title", "description", "dashboard-subheading"))
    assert "home" not in text.lower()
