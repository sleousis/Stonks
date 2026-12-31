"""A control the console hides or disables by role names the role it needs
(REQ-UX-ROLE-10): the shared permission note says it, and offers a viewer
"Request trader access". A scan of the console's source: a component that
asks ``can('...')`` holds the note, or stands in the list below with why."""

from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web" / "src" / "app"
_GATE = re.compile(r"(?:session|auth)\.can\(\s*'([\w.]+)'")
_TEMPLATE = re.compile(r"templateUrl: '\./([^']+)'")

#: Components that gate something other than an action, or whose note sits in
#: the component around or inside them.
NO_NOTE_NEEDED = {
    "pages/charts/chart.page.ts": "two wordings of the empty state, one says an admin loads prices",
    "pages/data/data-tabs.ts": "tabs of the data pages, the backfill tab is an admin page",
    "pages/data/data.page.ts": "links and panels of the admin's own pages, not an action",
    "pages/health/health-tabs.ts": "tabs of admin pages",
    "pages/home/first-use.ts": "a different next step for each role, not a hidden action",
    "pages/home/headlines-section.ts": "two wordings of the empty state, one says an admin adds news",
    "pages/home/index-charts.ts": "two wordings of the empty state, one says an admin loads prices",
    "pages/home/portfolio-card.ts": "a read-only token without the paper scope, worded in place",
    "pages/home/setup-card.ts": "the setup guide, only for people who can follow it",
    "pages/insights/insights.page.ts": "the admins' totals section, not an action",
    "pages/journal/journal-calendar.ts": "the read-only day note inside it carries the note",
    "pages/lab/factors/bench/factor-bench.page.ts": "the form inside it carries the note",
    "pages/notifications/notification-feed.ts": "every role may mark its own feed read",
    "pages/notifications/setup-card.ts": "every role may set up its own channels",
    "pages/options/options.page.ts": "two wordings of the empty state, one says an admin loads it",
    "pages/orders/ticks.page.ts": "a jump link to the runner, which carries the note",
    "pages/settings/settings.page.ts": "the admins' System tab",
    "pages/tickets/suggested-orders.ts": "the Approvals page around it carries the note",
    "shared/follow/follow-control.ts": "the follow panel and cards around it carry the note",
    "shared/ui/command-palette/command-palette.ts": "the palette hides what a role may not do "
    "(REQ-UX-NAV-8), and the chart's Watch button carries the note",
    "shared/ui/data-plan-note.ts": "itself a note, worded for an admin and for everyone else",
    "shared/ui/notification-bell.ts": "every role may pause its own alerts",
    "shared/ui/strategy-mutes.ts": "every role may mute its own alerts",
    "shared/ui/strip-halt-actions.ts": "the top bar, the Stop and resume page carries the note",
    "shared/ui/ticker-input/ticker-input.ts": "the picker it opens carries the note",
}


def _gated_without_note() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in sorted(WEB.rglob("*.ts")):
        if path.name.endswith(".spec.ts"):
            continue
        source = path.read_text(encoding="utf-8")
        if "@Component" not in source:
            continue
        template = _TEMPLATE.search(source)
        if template:
            source += (path.parent / template.group(1)).read_text(encoding="utf-8")
        gates = sorted(set(_GATE.findall(source)))
        if gates and "<app-permission-note" not in source:
            found[path.relative_to(WEB).as_posix()] = gates
    return found


def test_every_component_that_gates_by_role_says_which_role_it_needs() -> None:
    missing = {k: v for k, v in _gated_without_note().items() if k not in NO_NOTE_NEEDED}
    assert not missing, (
        f"add <app-permission-note permission='...'> next to what is hidden or disabled: {missing}"
    )


def test_the_exceptions_are_still_needed() -> None:
    stale = set(NO_NOTE_NEEDED) - set(_gated_without_note())
    assert not stale, f"these no longer need their exception: {sorted(stale)}"
