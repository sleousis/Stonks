"""Every deep link the notify layer can produce opens a console page.

A notification's link is opened by the service worker, the feed, email and
Telegram. A link with no console route lands on Not found. This guard reads
every ``deep_link=`` (and calendar ``link=``) the backend writes, plus the
``deep_link`` properties of alert hits, and resolves each against the
Angular routes in ``web/src/app/app.routes.ts`` and the page route files it
loads. A link expression the guard cannot read fails the run unless it is
a known pass-through (``PASS_THROUGHS``). Links stored before a page moved (``/alerts``, ``/subscriptions``,
``/approvals``, ``/signals``) must still resolve through a console redirect.

A page behind ``adminGuard`` (Health, Schedule, the audit log) is linked only
from an event for the admins. Anyone else would land on No access.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "stonks"
APP = ROOT / "web" / "src" / "app"

#: Links older notifications carry. Each must redirect to a real page.
LEGACY_LINKS = ("/alerts", "/subscriptions", "/approvals", "/signals?strategy=s1")


# ---- the links the backend writes ---------------------------------------------------


#: Expressions that forward a link without writing one: ``(file, source)``.
#: Each link they carry is read where it is first written (a ``deep_link=``
#: keyword or a ``deep_link`` property). Add one only for a pure pass-through.
PASS_THROUGHS = {
    ("src/stonks/access_alerts/watch.py", "signal.deep_link"),  # set by deep_link= on each signal
    ("src/stonks/app/notifications.py", "i.deep_link"),  # feed item to the API model
    ("src/stonks/notify/channels.py", "message.deep_link"),  # a Message into the webhook body
    # A What's new note's page, not a notification: tools/whats_new.py checks it against the menu.
    ("src/stonks/app/whats_new.py", "n.link"),
    # A quoted passage in the SEC archive, not a notification: test_filing_text.py checks it.
    ("src/stonks/app/filing_text.py", "passage_link(filing.url or '', p.text)"),
    # An invite's one-time sign-up link, not a notification: the API hands it
    # to the admin once (REQ-UX-HELP-8), and test_invites.py checks its page.
    ("src/stonks/api/routers/auth.py", "invite.url"),
    ("src/stonks/calendars/alert_kinds/base.py", "self.link"),  # set by link= in the kinds
    ("src/stonks/calendars/alerts.py", "hit.deep_link"),  # the property above
    ("src/stonks/notify/service.py", "link if isinstance(link, str) else None"),  # stored row
    ("src/stonks/notify/worker.py", "note['deep_link']"),  # the outbox row
    ("src/stonks/production/tick.py", "deep_link"),  # an argument, written by its callers
    # A page an assistant answer already links to, not a notification: the
    # terminal prints it, and link_of keeps only a path of the console.
    ("src/stonks/terminal/events.py", "link_of(page) if isinstance(page, Mapping) else ''"),
}


def _literals(node: ast.expr, constants: dict[str, str]) -> list[str] | None:
    """The links ``node`` builds, with each f-string placeholder as ``x``:
    one per branch of a conditional, none for ``None``. ``None`` when the
    guard cannot read it."""
    if isinstance(node, ast.Constant) and (node.value is None or isinstance(node.value, str)):
        return [] if node.value is None else [node.value]
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(str(value.value))
            else:
                parts.append("x")
        return ["".join(parts)]
    if isinstance(node, ast.Name) and node.id in constants:
        return [constants[node.id]]
    if isinstance(node, ast.IfExp):
        branches = [_literals(node.body, constants), _literals(node.orelse, constants)]
        if any(b is None for b in branches):
            return None
        return [link for b in branches if b is not None for link in b]
    return None


def _module_constants(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
            if (
                isinstance(target, ast.Name)
                and isinstance(value, ast.Constant)
                and isinstance(value.value, str)
            ):
                out[target.id] = value.value
    return out


@dataclass
class LinkScan:
    #: ``{link: [where]}`` for every link the guard read.
    links: dict[str, list[str]] = field(default_factory=dict)
    #: ``(file, source)`` of every link expression it could not read.
    unread: set[tuple[str, str]] = field(default_factory=set)
    #: ``{link: [where]}`` for every link someone other than an admin may get.
    for_anyone: dict[str, list[str]] = field(default_factory=dict)


def _is_admins(node: ast.expr | None) -> bool:
    return node is not None and ast.unparse(node) == "Audience.admins()"


def _not_for_admins(node: ast.expr) -> ast.expr:
    """The branch of ``admin link if audience.kind == 'admins' else link``
    that everyone else gets, else the whole expression."""
    if isinstance(node, ast.IfExp) and ast.unparse(node.test) == "audience.kind == 'admins'":
        return node.orelse
    return node


def scan_links(sources: dict[str, str]) -> LinkScan:
    """Every ``deep_link=`` and ``link=`` keyword, and every return of a
    ``deep_link`` property, in ``{file: source}``."""
    scan = LinkScan()
    for where, source in sources.items():
        tree = ast.parse(source)
        constants = _module_constants(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                kwargs = {k.arg: k.value for k in node.keywords}
                value = kwargs.get("deep_link")
                if value is not None and not _is_admins(kwargs.get("audience")):
                    for link in _literals(_not_for_admins(value), constants) or []:
                        scan.for_anyone.setdefault(link, []).append(f"{where}:{value.lineno}")
            values: list[ast.expr] = []
            if isinstance(node, ast.keyword) and node.arg in ("deep_link", "link"):
                values.append(node.value)
            elif isinstance(node, ast.FunctionDef) and node.name == "deep_link":
                values += [r.value for r in ast.walk(node) if isinstance(r, ast.Return) and r.value]
            for value in values:
                links = _literals(value, constants)
                if links is None:
                    scan.unread.add((where, ast.unparse(value)))
                    continue
                for link in links:
                    if link.startswith("/"):
                        scan.links.setdefault(link, []).append(f"{where}:{value.lineno}")
    return scan


def produced_scan() -> LinkScan:
    return scan_links(
        {
            path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(SRC.rglob("*.py"))
        }
    )


def produced_links() -> dict[str, list[str]]:
    """``{link: [where]}`` for every literal link the backend writes."""
    return produced_scan().links


# ---- the console's routes -----------------------------------------------------------


@dataclass
class Route:
    path: str
    children: list[Route] = field(default_factory=list)
    #: A string redirect target, or ``"<fn>"`` for a function redirect.
    redirect: str | None = None
    leaf: bool = True
    #: Behind ``adminGuard``, with everything below it.
    admin: bool = False


_PATH = re.compile(r"path:\s*'([^']*)'")
_REDIRECT = re.compile(r"redirectTo:\s*(?:'([^']*)'|(\())")
_COMMENT = re.compile(r"/\*.*?\*/|(?<![:'])//[^\n]*", re.S)
_ADMIN = re.compile(r"canActivate:\s*\[[^\]]*\badminGuard\b")
_LOAD_CHILDREN = re.compile(r"loadChildren:\s*\(\)\s*=>\s*import\('([^']+)'\)")


def _skip_string(text: str, i: int) -> int:
    """The index just past the string literal that starts at ``i``."""
    return text.index(text[i], i + 1) + 1


def _objects(text: str, start: int) -> list[str]:
    """The ``{...}`` objects of the route array whose ``[`` is at ``start``."""
    out, depth, begin = [], 0, 0
    i = start + 1
    while i < len(text):
        ch = text[i]
        if ch in "'`\"":
            i = _skip_string(text, i)
            continue
        if ch in "{[":
            if depth == 0 and ch == "{":
                begin = i
            depth += 1
        elif ch in "}]":
            if depth == 0:
                break
            depth -= 1
            if depth == 0 and ch == "}":
                out.append(text[begin : i + 1])
        i += 1
    return out


def _shallow(obj: str) -> str:
    """``obj`` without its nested objects and arrays (its own keys only)."""
    out, depth, i = [], 0, 0
    while i < len(obj):
        ch = obj[i]
        if ch in "'`\"":
            end = _skip_string(obj, i)
            if depth <= 1:
                out.append(obj[i:end])
            i = end
            continue
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        elif depth <= 1:
            out.append(ch)
        i += 1
    return "".join(out)


def _routes(text: str, start: int, base: Path) -> list[Route]:
    routes = []
    for obj in _objects(text, start):
        own = _shallow(obj)
        path = _PATH.search(own)
        if path is None:
            continue
        route = Route(path.group(1), admin=_ADMIN.search(obj.split("children:", 1)[0]) is not None)
        redirect = _REDIRECT.search(own)
        lazy = _LOAD_CHILDREN.search(own)
        if redirect is not None:
            route.redirect = redirect.group(1) if redirect.group(1) is not None else "<fn>"
        elif lazy is not None:
            route.children = _route_file(base / f"{lazy.group(1)}.ts")
            route.leaf = False
        elif "children:" in own:
            route.children = _routes(obj, obj.index("[", obj.index("children:")), base)
            # ``children: []`` only names a path the parent's page renders (the assistant's chat ids)
            route.leaf = not route.children
        routes.append(route)
    return routes


def _route_file(file: Path) -> list[Route]:
    text = _COMMENT.sub("", file.read_text(encoding="utf-8"))
    # `= [`, `default [` or a wrapper call like `= withConsent([`.
    marker = re.search(r"(=|default)\s*(?:\w+\(\s*)?\[", text)
    assert marker is not None, file
    return _routes(text, marker.end() - 1, file.parent)


def _matches(pattern: str, segments: list[str]) -> list[str] | None:
    parts = [p for p in pattern.split("/") if p]
    if len(parts) > len(segments):
        return None
    for part, seg in zip(parts, segments, strict=False):
        if not part.startswith(":") and part != seg:
            return None
    return segments[len(parts) :]


def reach(link: str, routes: list[Route], depth: int = 0) -> str | None:
    """Who the page of ``link`` opens for (following string redirects):
    ``"anyone"``, ``"admins"``, or None when no page has that address."""
    if depth > 5:
        return None
    path = re.split(r"[?#]", link, maxsplit=1)[0]
    return _reach([s for s in path.split("/") if s], routes, routes, depth)


def resolve(link: str, routes: list[Route]) -> bool:
    """Whether ``link`` reaches a page."""
    return reach(link, routes) is not None


def _reach(segments: list[str], routes: list[Route], top: list[Route], depth: int) -> str | None:
    for route in routes:
        if route.path == "**":
            continue
        rest = _matches(route.path, segments)
        if rest is None:
            continue
        if route.redirect is not None:
            if not route.path and rest:
                # an empty path redirects only the bare parent (pathMatch full)
                continue
            if route.redirect == "<fn>":
                return "anyone"
            target = route.redirect if route.redirect.startswith("/") else f"/{route.redirect}"
            return reach(target, top, depth + 1)
        if not rest and route.leaf:
            return "admins" if route.admin else "anyone"
        if route.children and (found := _reach(rest, route.children, top, depth)):
            return "admins" if route.admin else found
    return None


@pytest.fixture(scope="module")
def console_routes() -> list[Route]:
    return _route_file(APP / "app.routes.ts")


def test_the_guard_reads_links_and_routes(console_routes):
    links = produced_links()
    assert "/notifications" in links and "/health" in links
    assert any(link.startswith("/strategies/") for link in links)
    assert resolve("/strategies/abc", console_routes)
    assert resolve("/orders/ticks/t1", console_routes)
    assert not resolve("/no-such-page", console_routes)
    assert not resolve("/orders/ticks/t1/no-such-tab", console_routes)
    for admin_page in ("/health", "/health/service-levels", "/live", "/ops/schedule"):
        assert reach(admin_page, console_routes) == "admins", admin_page
    for page in ("/going-live", "/profile/live/pf_1", "/orders/c1", "/ops/halts", "/insights/risk"):
        assert reach(page, console_routes) == "anyone", page


def test_the_guard_fails_on_a_link_it_cannot_read():
    """A link the guard cannot read is reported, never skipped: a constant
    from another module or a call. A conditional link yields each branch."""
    source = "\n".join(
        [
            "from stonks import links",
            "publish(deep_link=links.APPROVALS)",
            "publish(deep_link=page_for(kind))",
            "publish(deep_link='/alerts' if hot else '/health')",
            "publish(deep_link=None)",
        ]
    )
    scan = scan_links({"src/stonks/x.py": source})
    assert set(scan.links) == {"/alerts", "/health"}
    assert scan.unread == {
        ("src/stonks/x.py", "links.APPROVALS"),
        ("src/stonks/x.py", "page_for(kind)"),
    }


def test_every_link_the_backend_writes_is_read():
    """Only the pass-throughs below may hide a link from the guard. Each
    forwards a link that is read where it is first written."""
    assert produced_scan().unread == PASS_THROUGHS


#: Where the high-urgency execution alerts are written (REQ-EXEC-OPS-6).
EXECUTION_ALERTS = (
    "engine/order_words.py",
    "production/auto_pause.py",
    "production/broker_health.py",
    "production/halts.py",
    "production/live/checks.py",
    "production/live/margin.py",
    "production/submit.py",
    "production/tick.py",
)
#: Calls that can be high urgency and have no runbook: the page is the answer.
NO_RUNBOOK = {"/", "/health"}


def high_urgency_links(source: str) -> list[list[str]]:
    """The links of every call in ``source`` whose ``urgency`` can be high."""
    tree = ast.parse(source)
    constants = _module_constants(tree)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        given = {k.arg: k.value for k in node.keywords}
        if "deep_link" in given and "'high'" in ast.unparse(given.get("urgency", ast.Constant(0))):
            out.append(_literals(given["deep_link"], constants) or [])
    return out


def test_every_high_urgency_execution_alert_links_to_its_runbook():
    """REQ-EXEC-OPS-6: the link opens the runbook section, in the console,
    for the person the alert wakes up."""
    page = (APP / "pages" / "help" / "runbooks.ts").read_text(encoding="utf-8")
    sections = set(re.findall(r"^    id: '([a-z-]+)'", page, re.M))
    for file in EXECUTION_ALERTS:
        calls = high_urgency_links((SRC / file).read_text(encoding="utf-8"))
        assert calls, file
        for links in calls:
            # ``/help/runbooks#drift``, or with the item it is about: ``?halt=x#drift``
            runbooks = [x for x in links if re.match(r"/help/runbooks(\?[a-z]+=x)?#", x)]
            assert runbooks, (file, links)
            assert {x.partition("#")[2] for x in runbooks} <= sections, (file, links)
            others = set(links) - set(runbooks)
            assert others <= NO_RUNBOOK or "/profile/live/x" in others, (file, links)


def test_no_alert_names_a_runbook_it_does_not_link():
    for file in EXECUTION_ALERTS:
        strings = [
            n.value
            for n in ast.walk(ast.parse((SRC / file).read_text(encoding="utf-8")))
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "See the" in n.value
        ]
        assert not [s for s in strings if "runbook." in s and len(s) < 300], file


def test_every_notification_link_opens_a_console_page(console_routes):
    broken = {
        link: where for link, where in produced_links().items() if not resolve(link, console_routes)
    }
    assert broken == {}, f"deep links with no console route: {broken}"


def test_the_guard_knows_who_gets_a_link():
    source = "\n".join(
        [
            "Event(audience=Audience.admins(), deep_link='/health')",
            "Event(audience=Audience.owner_of(pid), deep_link='/ops/schedule')",
            "Event(audience=audience, deep_link='/live')",
            "Event(audience=audience, deep_link='/logs' if audience.kind == 'admins' else '/orders')",
        ]
    )
    scan = scan_links({"src/stonks/x.py": source})
    assert set(scan.for_anyone) == {"/ops/schedule", "/live", "/orders"}


#: Files whose links reach only admins through an object of their own.
ADMIN_SENDERS = {"src/stonks/access_alerts/watch.py"}


def test_a_page_for_admins_is_linked_only_from_an_admin_alert(console_routes):
    """A trader who opens their own alert never lands on No access."""
    wrong = {
        link: kept
        for link, where in produced_scan().for_anyone.items()
        if reach(link, console_routes) == "admins"
        and (kept := [w for w in where if w.rsplit(":", 1)[0] not in ADMIN_SENDERS])
    }
    assert wrong == {}, f"admin pages linked from other people's alerts: {wrong}"


@pytest.mark.parametrize("link", LEGACY_LINKS)
def test_links_in_older_notifications_redirect_to_a_page(console_routes, link):
    assert resolve(link, console_routes), link
