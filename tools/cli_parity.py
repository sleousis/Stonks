"""The one table of shell commands and API routes (REQ-API-CLI-12).

    uv run python -m tools.cli_parity            # check docs/cli-parity.md
    uv run python -m tools.cli_parity --write    # write it again

Every command is in one of three groups here: it changes data and names the
routes that make the same service call (:data:`ROUTES`), it changes data and
only makes sense on the server (:data:`SHELL_ONLY`, with the reason), or it
only reads (:data:`READS`). ``tests/unit/test_cli_parity.py`` fails when a
command is in none or in two, when a route is not in ``web/openapi.json``, and
when the page is old.

The page also lists the other direction: every route that writes, with its
command, or a dash when only the console, MCP or another program calls it.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "cli-parity.md"
CONTRACT = ROOT / "web" / "openapi.json"

_INGEST = "POST /api/ingest/runs"
_SCHEDULE = "POST /api/schedule/{job}/run-now"
_USER = "PATCH /api/auth/users/{user_id}"

#: Commands that change data, and the routes for the same service call.
ROUTES: dict[str, tuple[str, ...]] = {
    "schedule": (_SCHEDULE,),
    "tick": ("POST /api/ticks",),
    "health": ("POST /api/health/run",),
    "ingest prices": (_INGEST,),
    "ingest fundamentals": (_INGEST,),
    "ingest metadata": (_INGEST,),
    "ingest intraday": (_INGEST,),
    "ingest macro": (_INGEST,),
    "ingest tvl": (_INGEST,),
    "ingest fx": (_INGEST,),
    "ingest borrow": (_INGEST,),
    "ingest funds": (_INGEST,),
    "ingest edgar": (_INGEST,),
    "ingest europe": (_INGEST,),
    "ingest aggregate": (_INGEST,),
    "ingest all-intervals": (_INGEST,),
    "ingest backfill run": ("POST /api/ingest/backfill/start",),
    "ingest backfill start": ("POST /api/ingest/backfill/start",),
    "ingest backfill pause": ("POST /api/ingest/backfill/pause",),
    "ingest backfill resume": ("POST /api/ingest/backfill/resume",),
    "ingest backfill retry": ("POST /api/ingest/backfill/retry",),
    "audit statements": (_INGEST,),
    "options ingest": (_INGEST,),
    "options paper-start": ("POST /api/options/runs",),
    "options paper-stop": ("POST /api/options/runs/{run_id}/stop",),
    "options paper-day": ("POST /api/options/runs/evaluate",),
    "options backtest": ("POST /api/options/backtests",),
    "calendars refresh": ("POST /api/calendars/refresh",),
    "registry promote": ("POST /api/strategies/{strategy_id}/promote",),
    "registry shadow": ("POST /api/strategies/{strategy_id}/shadow",),
    "registry retire": ("POST /api/strategies/{strategy_id}/retire",),
    "registry retrain": ("POST /api/model-versions/retrain",),
    "registry swap": ("POST /api/strategies/{strategy_id}/versions/{version}/swap",),
    "registry rollback": ("POST /api/strategies/{strategy_id}/versions/{version}/rollback",),
    "registry reject": ("POST /api/strategies/{strategy_id}/versions/{version}/reject",),
    "backup backup": ("POST /api/backups",),
    "backup verify": ("POST /api/backups/{backup_id}/verify",),
    "backup restore": ("POST /api/backups/{backup_id}/restore",),
    "backup prune": ("POST /api/backups",),
    "backup offsite push": (_SCHEDULE,),
    "backup offsite drill": (_SCHEDULE,),
    "universe create": ("POST /api/universes",),
    "universe update": ("PUT /api/universes/{universe_id}",),
    "universe delete": ("DELETE /api/universes/{universe_id}",),
    "universe refresh": ("POST /api/universes/{universe_id}/refresh",),
    "universe ensure": ("POST /api/universes/{universe_id}/ensure",),
    "universe import-index": ("POST /api/universes/index-history",),
    "universe delete-index-day": ("DELETE /api/universes/index-history/{index_id}/{day}",),
    "users create": ("POST /api/auth/users",),
    "users reset-password": ("POST /api/auth/users/{user_id}/password",),
    "users set-role": (_USER,),
    "users disable": (_USER,),
    "users enable": (_USER,),
    "users reset-2fa": ("DELETE /api/auth/users/{user_id}/mfa",),
    "users deploy-token": ("POST /api/auth/tokens",),
    "users sign-out": ("POST /api/people/{user_id}/sign-out",),
    "users approve": ("POST /api/auth/users/{user_id}/approve",),
    "users delete": ("DELETE /api/auth/users/{user_id}",),
    "users export": ("POST /api/account/exports",),
    "lab run": ("POST /api/lab/runs",),
    "lab sweep": ("POST /api/lab/sweeps",),
    "lab verify": ("POST /api/lab/verify",),
    "halts kill": ("POST /api/halts/kill",),
    "halts resume": ("POST /api/halts/{halt_id}/resume",),
    "halts clear": ("POST /api/halts/{halt_id}/clear",),
    "reconcile run": (_SCHEDULE,),
    "reconcile not-mine": ("POST /api/records/{record_id}/broker-months/not-mine",),
    "tca note": ("POST /api/tca/orders/{client_id}/notes",),
    "tca edit-note": ("PUT /api/tca/notes/{note_id}",),
    "tca refresh": ("POST /api/ticks",),
    "factors ranking save": ("POST /api/factors/rankings",),
    "factors ranking delete": ("DELETE /api/factors/rankings/{ranking_id}",),
    "factors ranking-model save": ("POST /api/factors/ranking-models",),
    "factors ranking-model train": ("POST /api/factors/ranking-models/{model_id}/train",),
    "factors ranking-model delete": ("DELETE /api/factors/ranking-models/{model_id}",),
    "factors bench": ("POST /api/factors/bench",),
    "factors ranktest": ("POST /api/factors/rank-tests",),
    "journal review": ("PUT /api/journal/trades/{trade_id}/review",),
    "journal playbook-add": ("POST /api/journal/playbooks",),
    "journal playbook-edit": ("PATCH /api/journal/playbooks/{playbook_id}",),
    "screener save": ("POST /api/screener/screens",),
    "screener delete": ("DELETE /api/screener/screens/{screen_id}",),
    "screener universe": ("POST /api/screener/universes",),
    "screener alert": ("PUT /api/screener/screens/{screen_id}/alert",),
    "screener alert-delete": ("DELETE /api/screener/screens/{screen_id}/alert",),
    "screener alerts-run": ("POST /api/screener/alerts/evaluate",),
    "orders place": ("POST /api/orders/manual",),
    "orders change": ("POST /api/orders/{client_id}/change",),
    "orders cancel": ("POST /api/orders/{client_id}/cancel",),
    "tickets approve": ("POST /api/tickets/approve",),
    "tickets reject": ("POST /api/tickets/{ticket_id}/reject",),
    "algos set": ("PUT /api/portfolios/{portfolio_id}/execution-algos",),
    "algos clear": ("DELETE /api/portfolios/{portfolio_id}/execution-algos",),
    "plan confirm": ("POST /api/planner/confirm",),
    "plans create": ("POST /api/plans",),
    "plans change": ("PUT /api/plans/{plan_id}", "POST /api/plans/{plan_id}/drafts"),
    "plans pause": ("POST /api/plans/{plan_id}/actions", "POST /api/plans/{plan_id}/drafts"),
    "plans resume": ("POST /api/plans/{plan_id}/actions", "POST /api/plans/{plan_id}/drafts"),
    "plans skip": ("POST /api/plans/{plan_id}/actions", "POST /api/plans/{plan_id}/drafts"),
    "plans end": ("POST /api/plans/{plan_id}/actions", "POST /api/plans/{plan_id}/drafts"),
    "plans run": ("POST /api/plans/run",),
    "price-alerts create": ("POST /api/price-alerts",),
    "price-alerts delete": ("DELETE /api/price-alerts/{alert_id}",),
    "price-alerts run": ("POST /api/price-alerts/evaluate",),
    "telegram link-code": ("POST /api/telegram/link-code",),
    "telegram unlink": ("DELETE /api/telegram/link",),
    "tax settings": ("PUT /api/tax/settings",),
    "tax rebuild": ("POST /api/tax/year/rebuild",),
    "futures import-contracts": ("POST /api/futures/contracts",),
    "futures import-prices": ("POST /api/futures/prices",),
    "futures open": ("POST /api/futures/books/{portfolio_id}",),
    "futures hold": ("PUT /api/futures/books/{portfolio_id}/position",),
    "futures run": ("POST /api/futures/run",),
    "cash-flows record": ("POST /api/portfolios/{portfolio_id}/cash-flows",),
    "cash-flows reverse": ("POST /api/portfolios/{portfolio_id}/cash-flows/{flow_id}/reverse",),
    "imports commit": ("POST /api/statement-imports",),
    "imports undo": ("POST /api/statement-imports/{import_id}/undo",),
    "imports save-mapping": ("POST /api/statement-imports/mappings",),
    "imports delete-mapping": ("DELETE /api/statement-imports/mappings/{mapping_id}",),
    "imports map": ("POST /api/statement-imports/symbols",),
    "live stage promote": ("POST /api/portfolios/{portfolio_id}/live/stage/promote",),
    "live stage demote": ("POST /api/portfolios/{portfolio_id}/live/stage/demote",),
    "live stage check-orders": ("POST /api/portfolios/{portfolio_id}/live/order-checks",),
    "live rehearsal record": ("POST /api/portfolios/{portfolio_id}/live/rehearsals",),
    "settings set": ("PUT /api/settings/system/{key}",),
    "settings reset": ("POST /api/settings/system/{key}/reset",),
    "starter install": ("POST /api/starter/install",),
    "ops restart": ("POST /api/ops/drain",),
    "ops drain": ("POST /api/ops/drain",),
    "ops cancel": ("POST /api/ops/drain/cancel",),
    "retention run": ("POST /api/ops/retention",),
    "data quarantine release": ("POST /api/data/quarantine/{bar_id}/release",),
    "raw-trades fetch": ("POST /api/raw-trades/fetch",),
    "record timestamps": ("PUT /api/records/{record_id}/timestamps",),
    "record publishing legal-check": ("POST /api/records/publishing/checks",),
    "record publishing data-agreement": ("POST /api/records/publishing/checks",),
    "record publishing switch": ("PUT /api/records/publishing/switch",),
    "ask": (
        "POST /api/assistant/conversations",
        "PATCH /api/assistant/conversations/{conversation_id}",
        "DELETE /api/assistant/conversations/{conversation_id}",
        "PUT /api/assistant/conversations/{conversation_id}/seen",
        "POST /api/assistant/conversations/{conversation_id}/messages",
        "DELETE /api/assistant/conversations/{conversation_id}/queue/{item_id}",
        "POST /api/assistant/turns/{turn_id}/stop",
    ),
    "chat": (
        "POST /api/assistant/conversations",
        "PATCH /api/assistant/conversations/{conversation_id}",
        "DELETE /api/assistant/conversations/{conversation_id}",
        "PUT /api/assistant/conversations/{conversation_id}/seen",
        "POST /api/assistant/conversations/{conversation_id}/messages",
        "POST /api/assistant/conversations/{conversation_id}/queue/return",
        "POST /api/assistant/conversations/{conversation_id}/queue/release",
        "POST /api/assistant/turns/{turn_id}/stop",
        "POST /api/assistant/turns/{turn_id}/resume",
    ),
    "data source move": ("POST /api/source-moves",),
    "data source decide": ("POST /api/source-moves/{move_id}/decide",),
}

#: Commands that change something and have no route on purpose.
SHELL_ONLY: dict[str, str] = {
    "db init": "The app migrates both databases itself when it starts.",
    "users bootstrap": "It runs before anyone can sign in.",
    "security rewrap": "It needs the old and the new master key, which only the server has.",
    "backup restore-snapshot": "It fills a new data folder on the server before an app runs there.",
    "backup undo-restore": "Stonks does not start on the folder before it ran.",
    "backup offsite setup": "It marks a disk or a share of the server, by hand and once.",
    "backup offsite fetch": "It writes a backup to a folder on the server.",
    "halts drill": "It works on a scratch copy and a simulated broker, so nothing real stops.",
    "live reconcile": "The app does it by itself before it sends orders.",
    "reconcile settle-stop": "A rare repair from the drift runbook. A person types what they read at the broker.",
    "factors rank-gap": "It only counts its two runs in the ledger. The app has no job for it yet.",
    "record declare": "The app has no page for declared records yet. The operator declares one.",
    "record correct": "The operator writes the reason for a changed session.",
    "record seal": "The app seals every record itself after each session.",
    "record stamp": "The app sends the due timestamps itself every hour.",
    "ideas run": "It tests the shipped ideas on a copy of the lake. The results are files of the source code.",
    "assistant eval": "It is a developer check. `--record` writes a file of the source code.",
    "serve": "It is the app.",
    "mcp": "It is a client of the app.",
    "telegram poll": "The app runs the bot itself.",
}

#: Commands that only read or work something out.
READS: frozenset[str] = frozenset({
    "pnl", "report", "db info", "ingest exchanges", "ingest backfill status",
    "ingest backfill failed", "ingest backfill preview", "registry list", "registry show", "registry history",
    "registry versions", "registry version-history", "registry candidates", "registry swap-check",
    "registry calibration", "backup list", "backup check-restore", "backup offsite keygen",
    "backup offsite list", "backup offsite status", "universe list", "universe show",
    "universe coverage", "universe history", "universe listed", "universe members",
    "users list", "users signups",
    "lab forecasters", "lab ic", "lab importance", "lab objectives", "lab tuners", "halts list",
    "reconcile list", "reconcile months", "reconcile show", "tca summary", "tca journal", "tca order", "tca intraday", "tca calibrate",
    "tca note-history", "tca quality", "raw-trades status", "raw-trades plan",
    "journal trades", "journal show", "journal calendar", "journal breakdown", "journal mistakes",
    "journal playbooks", "journal labels", "options chain", "options strategies",
    "options covered-calls", "options iv-history", "options stress", "options surface",
    "options runs",
    "ideas list", "ideas check", "factors sources",
    "factors list", "factors show", "factors check", "factors values", "factors tearsheet",
    "factors dataset", "factors ranking list", "factors ranking show", "factors ranking scores",
    "factors ranking versions",
    "factors ranking explain", "factors ranking-model list", "factors ranking-model show",
    "audit source-compare", "factors ranktest-verify", "audit filing-review draw", "audit filing-review score",
    "audit sample-check", "live record", "record list", "record show", "record verify",
    "audit filed-facts", "calendars show", "calendars news", "calendars earnings-check",
    "screener metrics", "screener presets", "screener run", "screener list", "screener alerts",
    "screener alert-events", "golive check", "orders preview", "orders list", "tickets list",
    "tickets show", "algos list", "algos show", "algos parents", "plan preview",
    "plans list", "plans show", "plans dates", "plans rebalance", "plans replay",
    "price-alerts list", "price-alerts events", "telegram status", "tax gains", "tax dividends",
    "tax lots", "tax pack", "tax files", "cash-flows list", "futures contracts", "futures show", "imports preview", "imports presets",
    "imports list", "imports mappings", "live soak-report", "live journal", "live preview",
    "live stage show", "live stage report", "live stage path", "live rehearsal list",
    "live downtime", "live route-report", "record progress", "record reports", "record preview",
    "record publishing show", "settings list", "starter list",
    "studio tradingview",
    "ops away", "ops status", "retention show", "data quarantine list",
    "data source list",
})  # fmt: skip


def commands() -> dict[str, Any]:
    """Every command of the real tree by its full name."""
    import typer

    from stonks import cli

    def walk(command: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[str, Any]]:
        children = getattr(command, "commands", None)
        if children is None:
            yield " ".join(path), command
            return
        for name, child in children.items():
            yield from walk(child, (*path, name))

    return dict(walk(typer.main.get_command(cli.app)))


def write_routes(contract: Path = CONTRACT) -> list[str]:
    """``POST /api/ticks`` and every other route that is not a read."""
    spec = json.loads(contract.read_text(encoding="utf-8"))
    return sorted(
        (
            f"{method.upper()} {path}"
            for path, methods in spec["paths"].items()
            for method in methods
            if method in ("post", "put", "patch", "delete")
        ),
        key=lambda route: (route.split(" ", 1)[1], route),
    )


def render(routes: Sequence[str]) -> str:
    """The page: command to route, shell only, then route to command."""
    by_route: dict[str, list[str]] = defaultdict(list)
    for command, named in ROUTES.items():
        for route in named:
            by_route[route].append(command)
    lines = [
        "# Shell commands and API routes",
        "",
        "Generated by `uv run python -m tools.cli_parity --write`. Do not edit by hand.",
        "",
        "The shell and the API are two ways to the same work. This page says which command and "
        "which route do the same thing.",
        "",
        "## Commands that change data",
        "",
        "| Command | Route |",
        "|---|---|",
        *(
            f"| `stonks {command}` | {', '.join(f'`{r}`' for r in named)} |"
            for command, named in sorted(ROUTES.items())
        ),
        "",
        "## Commands that only exist in the shell",
        "",
        "| Command | Why there is no route |",
        "|---|---|",
        *(f"| `stonks {command}` | {why} |" for command, why in sorted(SHELL_ONLY.items())),
        "",
        "## Routes that write",
        "",
        "A dash means no command: the console, MCP or another program calls the route.",
        "",
        "| Route | Command |",
        "|---|---|",
        *(
            f"| `{route}` | {', '.join(f'`stonks {c}`' for c in by_route[route]) or '-'} |"
            for route in routes
        ),
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    text = render(write_routes())
    if "--write" in (sys.argv[1:] if argv is None else argv):
        PAGE.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {PAGE}")
        return 0
    if not PAGE.is_file() or PAGE.read_text(encoding="utf-8") != text:
        print(f"{PAGE} is old: run `uv run python -m tools.cli_parity --write`")
        return 1
    print("the page is current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
