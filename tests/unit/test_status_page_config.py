"""The public status page's Gatus config (deploy/status/gatus.yaml): it
pages only on real outages and says nothing a public page must not."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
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


# --- The Stonks front end (deploy/status/web) -------------------------------
# build-gatus.ps1 swaps it in for Gatus's own web/static. Every file in it is
# public (Gatus lists folders), so it must say nothing private and fetch
# nothing from anywhere else.

STATUS_DIR = CONFIG.parent
WEB = STATUS_DIR / "web"
BUILD = STATUS_DIR / "build-gatus.ps1"
REPO = CONFIG.parents[2]
BRAND_MARK = REPO / "web" / "src" / "app" / "shared" / "ui" / "brand-mark.ts"
TEXT_SUFFIXES = {".html", ".css", ".js", ".json"}
# The only outside address the page may name: the Gatus credit (a link,
# never a fetch). The SVG namespace is an identifier, not a request.
ALLOWED_URLS = {"https://gatus.io", "http://www.w3.org/2000/svg"}
ALLOWED_TEMPLATE = {
    "{{ .UI.Title }}",
    "{{ .UI.Description }}",
    "{{ .UI.Header }}",
    "{{ .UI.DashboardHeading }}",
    "{{ .UI.DashboardSubheading }}",
    "{{ .Theme }}",
    "{{ range .UI.Buttons }}",
    "{{ .Link }}",
    "{{ .Name }}",
    "{{ end }}",
}
BRASS = ("#c9952f", "#8a5f0c", "#e2b552", "#d9a83f", "#f6ecd6", "brass")


def _web_files() -> dict[str, str]:
    return {
        p.name: p.read_text(encoding="utf-8")
        for p in sorted(WEB.iterdir())
        if p.is_file() and p.suffix in TEXT_SUFFIXES
    }


def _parts() -> dict[str, Any]:
    return json.loads((WEB / "parts.json").read_text(encoding="utf-8"))


def _ts_constant(source: str, name: str) -> str:
    match = re.search(rf"export const {name}\s*=\s*((?:\s*'[^']*'\s*\+?)+);", source)
    assert match, name
    return "".join(re.findall(r"'([^']*)'", match.group(1)))


def test_the_front_end_has_every_file_the_build_and_page_need():
    for name in (
        "index.html",
        "status.css",
        "status.js",
        "theme.js",
        "manifest.json",
        "parts.json",
    ):
        assert (WEB / name).is_file(), name


def test_every_part_on_the_page_is_a_real_check_and_every_check_is_on_the_page():
    spec = _parts()
    config = _config()
    listed = {
        e["name"]: e["group"] for e in config["endpoints"] if e["group"] != spec["verdictGroup"]
    }
    parts = {p["name"]: p for p in spec["parts"]}
    assert set(parts) == set(listed)
    for name, part in parts.items():
        assert part["group"] == listed[name], name
        assert part["group"] in spec["groups"], name
        assert isinstance(part["responseTime"], bool), name
        assert part["description"].endswith("."), name
    verdict = {e["name"] for e in config["endpoints"] if e["group"] == spec["verdictGroup"]}
    assert spec["verdictCheck"] in verdict
    assert set(spec["appParts"]) <= {n for n, g in listed.items() if g == spec["appGroup"]}


def test_parts_that_read_the_board_are_flagged_so_a_dead_app_shows_them_unknown():
    """While the console or API is down every board check fails, but those
    parts are unknown, not down. The page knows them by `board: true`.
    "Health checks" is the board route itself, so its failure is real."""
    spec = _parts()
    board = {
        e["name"]
        for e in _config()["endpoints"]
        if e.get("url") == BOARD_URL and e["group"] != spec["verdictGroup"]
    }
    board.discard("Health checks")
    flagged = {p["name"] for p in spec["parts"] if p["board"] is True}
    assert flagged == board
    assert all(isinstance(p["board"], bool) for p in spec["parts"])
    assert not flagged & set(spec["appParts"])


def test_the_page_fetches_nothing_from_outside_and_names_no_private_address():
    for name, text in _web_files().items():
        for url in re.findall(r"https?://[^\s\"'<>)]+", text):
            assert url.rstrip("/") in ALLOWED_URLS, (name, url)
        for private in (
            "127.0.0.1",
            "localhost",
            "ts.net",
            "tailnet",
            ":8001",
            ":8090",
            ":8443",
            ":8096",
            "eodhd",
        ):
            assert private not in text.lower(), (name, private)


def test_every_asset_the_page_loads_is_served_by_the_page_itself():
    """src and href in the page, url() in the CSS and fetch() in the script
    all point at this server: a path starting with one slash."""
    files = _web_files()
    html = files["index.html"]
    for ref in re.findall(r"(?:src|href)=\"([^\"]+)\"", html):
        if ref.startswith(("{{", "#")) or ref == "https://gatus.io":
            continue
        assert ref.startswith("/") and not ref.startswith("//"), ref
    for ref in re.findall(r"url\(['\"]?([^'\")]+)", files["status.css"]):
        assert ref.startswith(("/fonts/", "#")), ref
    for ref in re.findall(r"getJSON\('([^']+)'", files["status.js"]):
        assert ref.startswith("/") and not ref.startswith("//"), ref
    for icon in _parts_manifest_icons():
        assert icon.startswith("/icons/"), icon


def _parts_manifest_icons() -> list[str]:
    manifest = json.loads((WEB / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "Stonks status"
    return [i["src"] for i in manifest["icons"]]


def test_every_local_asset_is_in_the_front_end_or_copied_by_the_build():
    files = _web_files()
    copied = _build_assets()
    refs = set(re.findall(r"(?:src|href)=\"(/[^\"]+)\"", files["index.html"]))
    refs |= set(re.findall(r"url\('(/[^']+)'\)", files["status.css"]))
    refs |= set(_parts_manifest_icons())
    refs |= {"/parts.json"}
    for ref in refs:
        rel = ref.lstrip("/")
        assert (WEB / rel).is_file() or rel in copied, ref
        if rel in copied:
            assert (REPO / "web" / "public" / rel).is_file(), rel


def _build_assets() -> list[str]:
    script = BUILD.read_text(encoding="utf-8")
    block = re.search(r"\$ConsoleAssets = @\((.*?)\n\)", script, re.S)
    assert block
    return re.findall(r"'([^']+)'", block.group(1))


def test_every_font_ships_with_its_licence():
    assets = _build_assets()
    fonts = [a for a in assets if a.endswith(".woff2")]
    assert fonts
    assert "fonts/ARCHIVO-OFL.txt" in assets
    assert "fonts/MARTIAN-MONO-OFL.txt" in assets
    for font in fonts:
        family = "fonts/ARCHIVO-OFL.txt" if "archivo" in font else "fonts/MARTIAN-MONO-OFL.txt"
        assert family in assets, font
    footer = _web_files()["index.html"]
    assert "/fonts/ARCHIVO-OFL.txt" in footer and "/fonts/MARTIAN-MONO-OFL.txt" in footer


def test_the_copy_has_no_em_dash_and_no_money_colour():
    for name, text in _web_files().items():
        assert "\u2014" not in text, name
        assert "&mdash;" not in text, name
        lowered = text.lower()
        for brass in BRASS:
            assert brass not in lowered, (name, brass)


def test_the_template_uses_only_the_fields_gatus_fills():
    """index.html runs as a Go template at every start: anything else
    stops Gatus."""
    html = _web_files()["index.html"]
    for tag in re.findall(r"\{\{.*?\}\}", html):
        assert tag in ALLOWED_TEMPLATE, tag
    assert html.count("{{") == html.count("}}")
    for name, text in _web_files().items():
        if name != "index.html":
            assert "{{" not in text, name


def test_the_page_locks_itself_to_its_own_server():
    html = _web_files()["index.html"]
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html)
    assert csp
    policy = csp.group(1)
    for directive in (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "connect-src 'self'",
        "base-uri 'none'",
    ):
        assert directive in policy, directive
    assert "unsafe-inline" not in policy
    # No inline script and no inline style: the policy would block them.
    for script in re.findall(r"<script\b([^>]*)>(.*?)</script[^>]*>", html, re.S | re.I):
        assert "src=" in script[0] and not script[1].strip(), script
    lower = html.lower()
    assert "<style" not in lower
    assert " style=" not in lower
    assert "data-stonks-status" in html


def test_the_lockup_is_the_console_brand_mark():
    source = BRAND_MARK.read_text(encoding="utf-8")
    html = _web_files()["index.html"]
    for name in ("TICKET_PATH", "RISING_LINE", "WORDMARK_PATH"):
        assert f'd="{_ts_constant(source, name)}"' in html, name
    assert 'viewBox="2 8 144 24"' in html
    assert '<circle cx="767" cy="-466" r="38"' in html
    assert '<circle cx="1150" cy="-466" r="38"' in html


def test_the_page_says_stonks_not_gatus():
    ui = _config()["ui"]
    assert "custom-css" not in ui
    assert ui["dashboard-heading"] == "Stonks status"
    assert ui["header"] == "Status"
    assert ui["dark-mode"] is False
    text = " ".join(_web_files().values())
    for stock in (
        "Search endpoints",
        "Filter by",
        "Sort by",
        "Past Announcements",
        "Healthy",
        "Unhealthy",
    ):
        assert stock not in text, stock


def test_the_bars_have_enough_events_for_thirty_days():
    assert _config()["storage"]["maximum-number-of-events"] >= 500


def test_the_front_end_is_plain_ascii():
    """Gatus serves the files without a charset: escape anything else."""
    for name, text in _web_files().items():
        assert text.isascii(), name


# --- Platform parts from the native monitor (stonks-monitor) ----------------
# Gatus polls the monitor's token board on loopback. The board has the app
# board's shape plus "updating". The public page shows states only.

MONITOR_URL = "${STONKS_STATUS_MONITOR_URL}${STONKS_STATUS_MONITOR_BOARD_PATH}"
EXAMPLE_BOARD = STATUS_DIR / "monitor-board.example.json"
MONITOR_KEYS = {"containers", "resources", "model_server", "updates", "monitoring"}
_COND = re.compile(r"^\[(STATUS|RESPONSE_TIME|BODY)\]((?:\.\w+)*)\s*(==|!=|<)\s*(.+)$")


def _resolve(body: dict[str, Any], path: str) -> Any:
    node: Any = body
    for key in path.strip(".").split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _gatus_str(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def _passes(endpoint: dict[str, Any], body: dict[str, Any], status: int = 200) -> bool:
    """A small evaluator for the condition forms gatus.yaml uses."""
    for condition in endpoint["conditions"]:
        match = _COND.match(condition)
        assert match, condition
        kind, path, op, want = match.groups()
        if kind == "STATUS":
            got: Any = str(status)
        elif kind == "RESPONSE_TIME":
            got = "5"
        else:
            got = _gatus_str(_resolve(body, path))
        if op == "<":
            ok = float(got) < float(want)
        elif want.startswith("any("):
            options = [w.strip() for w in want[4:-1].split(",")]
            ok = got in options
        else:
            ok = (got == want) if op == "==" else (got != want)
        if not ok:
            return False
    return True


def _monitor_endpoints() -> dict[str, dict[str, Any]]:
    return {n: e for n, e in _endpoints().items() if e.get("url") == MONITOR_URL}


def _board() -> dict[str, Any]:
    return json.loads(EXAMPLE_BOARD.read_text(encoding="utf-8"))


def test_the_platform_parts_poll_the_monitor_board():
    endpoints = _monitor_endpoints()
    assert {
        "Monitoring",
        "Containers",
        "Server resources",
        "AI model server",
        "Updates",
        "No update in progress",
    } == set(endpoints)
    for name, endpoint in endpoints.items():
        expected = "Status" if name == "No update in progress" else "Platform"
        assert endpoint["group"] == expected, name


def test_the_monitor_checks_are_off_until_the_monitor_token_is_set():
    """Before the monitor is installed the Platform parts would all fail on
    the public page: run-gatus.ps1 turns them off instead."""
    for name, endpoint in _monitor_endpoints().items():
        assert endpoint["enabled"] == "${STONKS_STATUS_MONITOR_ENABLED}", name
    script = (STATUS_DIR / "run-gatus.ps1").read_text(encoding="utf-8")
    assert "STONKS_STATUS_MONITOR_ENABLED" in script
    assert "'STONKS_MONITOR_TOKEN'" in script


def test_the_monitor_board_takes_its_own_token_on_loopback_only():
    for name, endpoint in _monitor_endpoints().items():
        auth = endpoint["headers"]["Authorization"]
        assert auth == "Bearer ${STONKS_MONITOR_TOKEN}", name
        assert "STONKS_STATUS_TOKEN" not in auth, name
    script = (STATUS_DIR / "run-gatus.ps1").read_text(encoding="utf-8")
    assert "'http://127.0.0.1:8096'" in script


def test_only_the_critical_platform_parts_alert():
    """Critical platform alerts go out through Gatus, so they arrive with
    the app dead: the monitor silent, a container down and a disk or clock
    fault (the monitor turns exactly those into a down part). The model
    server and updates never page here, and an update in progress is never
    an outage. Warnings go through the app's notify routing."""
    alerting = {n for n, e in _monitor_endpoints().items() if "alerts" in e}
    assert alerting == {"Monitoring", "Containers", "Server resources"}
    for name in alerting:
        alerts = _monitor_endpoints()[name]["alerts"]
        assert [a["type"] for a in alerts] == ["telegram"], name
        assert "failure-threshold" not in alerts[0], name  # the default: 3 checks


def test_a_stuck_monitor_fails_its_own_part():
    board = _board()
    board["components"]["monitoring"]["state"] = "down"
    failing = {n for n, e in _monitor_endpoints().items() if not _passes(e, board)}
    assert failing == {"Monitoring"}


def test_the_example_board_passes_every_monitor_check():
    board = _board()
    assert set(board["components"]) == MONITOR_KEYS
    for name, endpoint in _monitor_endpoints().items():
        assert _passes(endpoint, board), name


def test_only_a_down_component_fails_its_part():
    endpoints = _monitor_endpoints()
    for key, part in (
        ("containers", "Containers"),
        ("resources", "Server resources"),
        ("model_server", "AI model server"),
        ("updates", "Updates"),
        ("monitoring", "Monitoring"),
    ):
        for state in ("up", "degraded", "unknown", "off"):
            board = _board()
            board["components"][key]["state"] = state
            assert _passes(endpoints[part], board), (part, state)
        board = _board()
        board["components"][key]["state"] = "down"
        failing = {n for n, e in endpoints.items() if not _passes(e, board)}
        assert failing == {part}, key


def test_a_missing_component_fails_so_a_contract_mismatch_shows():
    board = _board()
    del board["components"]["resources"]
    assert not _passes(_monitor_endpoints()["Server resources"], board)


def test_an_update_in_progress_fails_only_the_updating_check():
    board = _board()
    board["updating"] = True
    failing = {n for n, e in _monitor_endpoints().items() if not _passes(e, board)}
    assert failing == {"No update in progress"}
    assert _parts()["updatingCheck"] == "No update in progress"


def test_a_refused_token_fails_every_monitor_check():
    for name, endpoint in _monitor_endpoints().items():
        assert not _passes(endpoint, _board(), status=401), name


def test_the_example_board_says_nothing_a_public_page_must_not():
    """States and fixed sentences only: no figures, hosts or names."""
    board = _board()
    allowed = {"up", "degraded", "down", "off", "unknown"}
    assert board["overall"] in {"up", "degraded", "down"}
    assert isinstance(board["updating"], bool)
    for key, component in board["components"].items():
        assert component["state"] in allowed, key
        assert component["group"] == "platform", key
        assert not re.search(r"\d", component["message"]), key
        assert component["message"].endswith("."), key


def test_parts_from_the_monitor_are_flagged_so_a_silent_monitor_shows_them_unknown():
    spec = _parts()
    assert spec["monitorParts"] == ["Monitoring"]
    reported = {n for n, e in _monitor_endpoints().items() if e["group"] != spec["verdictGroup"]}
    reported -= set(spec["monitorParts"])
    flagged = {p["name"] for p in spec["parts"] if p.get("monitor") is True}
    assert flagged == reported
    for part in spec["parts"]:
        assert isinstance(part.get("monitor", False), bool), part["name"]
        assert not (part.get("monitor") and part["board"]), part["name"]


def test_the_page_script_knows_the_monitor_and_the_update_verdict():
    script = _web_files()["status.js"]
    for needle in ("monitorParts", "updatingCheck", "Stonks is updating"):
        assert needle in script, needle


def test_the_page_script_parses():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    result = subprocess.run(
        [node, "--check", str(WEB / "status.js")], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr


def _verdicts(cases: dict[str, list[tuple[str, str, bool]]]) -> dict[str, dict[str, Any]]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    harness = Path(__file__).with_name("status_page_verdict.js")
    args = [node, str(harness), str(WEB / "status.js"), str(WEB / "parts.json"), "-"]
    with tempfile.TemporaryDirectory() as tmp:
        cases_file = Path(tmp) / "cases.json"
        cases_file.write_text(json.dumps(cases), encoding="utf-8")
        args[-1] = str(cases_file)
        result = subprocess.run(args, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _checks(
    *, app: bool = True, monitor: bool = True, containers: bool = True, update: bool = False
) -> list[tuple[str, str, bool]]:
    return [
        ("All systems normal", "Status", app and monitor and containers),
        ("No update in progress", "Status", monitor and not update),
        ("Web console", "Console and API", app),
        ("API", "Console and API", app),
        ("Daily tick", "Trading", app),
        ("Monitoring", "Platform", monitor),
        ("Containers", "Platform", monitor and containers),
        ("Updates", "Platform", monitor),
    ]


def test_the_verdict_reads_the_platform_parts():
    got = _verdicts(
        {
            "normal": _checks(),
            "containers": _checks(containers=False),
            "monitor": _checks(monitor=False),
            "app": _checks(app=False),
            "updating": _checks(app=False, update=True),
            "update_app_up": _checks(update=True),
            "app_and_monitor": _checks(app=False, monitor=False),
        }
    )
    assert got["normal"]["id"] == "normal"
    assert got["containers"] == {"id": "partial:Containers", "down": ["Containers"], "unknown": []}
    # A silent monitor is one outage, and the parts it reports on are unknown.
    monitor_parts = sorted(p["name"] for p in _parts()["parts"] if p.get("monitor"))
    assert got["monitor"]["id"] == "partial:Monitoring"
    assert got["monitor"]["down"] == ["Monitoring"]
    assert sorted(got["monitor"]["unknown"]) == monitor_parts
    assert got["app"]["id"] == "app-down"
    # An update shows as an update, not an outage (CD-28).
    assert got["updating"]["id"] == "updating"
    assert got["update_app_up"]["id"] == "normal"
    # Only a monitor that answers can say an update is under way.
    assert got["app_and_monitor"]["id"] == "app-down"
