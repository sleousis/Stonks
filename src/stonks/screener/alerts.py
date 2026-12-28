"""Scheduled screen alerts (roadmap 23.17).

A saved screen can alert its owner. The ``screen_alerts`` scheduler job
runs every due alert on the day's data and compares the matches with the
names the screen matched last time (``screen_alert_matches``). Names that
newly match (and, when the alert asks for it, names that dropped out) go to
the owner through the notification router, in the ``screen_alert`` category, so the person's channels, quiet hours and
category switch apply. It only notifies: nothing trades.

- The first run of an alert stores its matches as a baseline and sends
  nothing. Every name would be "new" otherwise.
- Drop-outs are a separate switch per alert (``notify_dropped``, off by
  default, REQ-UNIV-SALRT-6). New names and drop-outs of one run are one
  notification.
- ``daily`` alerts run on every run of the job, ``weekly`` ones on their
  weekday. When that weekday is a market holiday, a weekly alert runs on
  the next trading day of the same week (REQ-NOTIF-SCREEN-6). An alert runs
  at most once per day (``last_as_of``), so a rerun of the job is harmless.
- A screen that fails (too many candidates, a deleted universe, over its
  time limit) records ``last_error`` and the other alerts still run. The
  third failure in a row tells the owner once (REQ-NOTIF-SCREEN-9).
- Alerts of a disabled person, or of a person whose role can no longer
  manage alerts, do not run (REQ-UNIV-SALRT-9).
- The whole run has a time budget (``run_seconds``), so it ends before the
  next scheduled job. Alerts it does not reach record why and go first in
  the next run: alerts run in the order they were last tried.

The screen itself runs through ``run``, so the scheduler backends and the
API service pass their own way of reaching the lake.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote

from stonks.accounts import Role
from stonks.auth.policy import Permission, role_may
from stonks.core.cancel import checkpoint
from stonks.core.progress import step
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event, name_some
from stonks.screener.spec import ScreenSpec
from stonks.store.state import SqliteState

_log = get_logger("stonks.screener.alerts")

Cadence = Literal["daily", "weekly"]
#: Runs one screen on a day and returns the tickers it matched.
Runner = Callable[[ScreenSpec, date], Sequence[str]]
Publish = Callable[[Event], Any]
#: True when the market is open on that day.
IsSession = Callable[[date], bool]

#: Said in every notification (REQ-UNIV-SALRT-7, PRODUCT.md: no nudging).
RESEARCH_ONLY = "This is a research match, not a signal to trade."
#: ``last_error`` of an alert the run had no time left for.
NOT_REACHED = "The alert run ran out of time before this screen. It goes first in the next run."
#: Failed runs in a row that tell the owner, once (REQ-NOTIF-SCREEN-9).
FAILURES_TO_TELL = 3


@dataclass(frozen=True)
class ScreenAlertRule:
    screen_id: str
    owner_id: str
    name: str
    spec: ScreenSpec
    cadence: Cadence
    weekday: int | None
    last_as_of: date | None
    #: Also tell the owner about names that left the screen.
    notify_dropped: bool = False


@dataclass(frozen=True)
class ScreenAlertFinding:
    """Names a screen newly matched, or that left it, on ``as_of``."""

    screen_id: str
    owner_id: str
    name: str
    as_of: date
    new: tuple[str, ...]
    matched: int
    #: Names that no longer match, when the alert reports them.
    dropped: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScreenAlertRunSummary:
    alerts: int
    ran: int
    baselines: int
    fired: int
    published: int
    failed: int
    findings: tuple[ScreenAlertFinding, ...] = field(default=())

    def as_dict(self) -> dict[str, int]:
        return {
            "alerts": self.alerts,
            "ran": self.ran,
            "baselines": self.baselines,
            "fired": self.fired,
            "published": self.published,
            "failed": self.failed,
        }


def is_due(rule: ScreenAlertRule, as_of: date, *, is_session: IsSession | None = None) -> bool:
    """True when the alert has not run on ``as_of`` and its cadence says
    it runs that day. With ``is_session``, a weekly alert whose weekday was
    a holiday runs on the next trading day of that week instead."""
    if rule.last_as_of is not None and rule.last_as_of >= as_of:
        return False
    if rule.cadence != "weekly" or rule.weekday is None:
        return True
    if rule.weekday == as_of.weekday():
        return True
    if is_session is None or rule.weekday > as_of.weekday():
        return False
    planned = as_of - timedelta(days=as_of.weekday() - rule.weekday)
    if rule.last_as_of is not None and rule.last_as_of >= planned:
        return False  # it already ran in this week
    try:
        if not is_session(as_of):
            return False
        # every day from the weekday up to today was closed
        return not any(
            is_session(planned + timedelta(days=i)) for i in range((as_of - planned).days)
        )
    except Exception as exc:  # a day outside the calendar's range: the weekday rule holds
        _log.warning("screen_alerts.calendar_failed", error=str(exc))
        return False


def load_alerts(state: SqliteState) -> list[ScreenAlertRule]:
    """Every enabled alert of an active person, with its screen, the one
    tried longest ago first (``updated_at``), so a run that is out of time
    never skips the same alert twice in a row."""
    rows = state.sql(
        "SELECT a.screen_id, a.owner_id, a.cadence, a.weekday, a.last_as_of,"
        " a.notify_dropped, s.name, s.spec_json, u.role"
        " FROM screen_alerts a JOIN screens s ON s.id = a.screen_id"
        " JOIN users u ON u.id = a.owner_id"
        " WHERE a.enabled = 1 AND u.status = 'active' ORDER BY a.updated_at, a.created_at,"
        " a.screen_id"
    )
    out: list[ScreenAlertRule] = []
    for r in rows:
        if not may_alert(r["role"]):
            continue
        try:
            spec = ScreenSpec.model_validate_json(r["spec_json"])
        except ValueError as exc:  # a metric that no longer exists
            _log.warning("screen_alerts.bad_spec", screen_id=r["screen_id"], error=str(exc))
            continue
        out.append(
            ScreenAlertRule(
                screen_id=r["screen_id"],
                owner_id=r["owner_id"],
                name=r["name"],
                spec=spec,
                cadence=r["cadence"],
                weekday=r["weekday"],
                last_as_of=date.fromisoformat(r["last_as_of"]) if r["last_as_of"] else None,
                notify_dropped=bool(r["notify_dropped"]),
            )
        )
    return out


def may_alert(role: str | None) -> bool:
    """Whether a person of ``role`` may keep alerts running
    (``notifications.manage``, REQ-UNIV-SALRT-9)."""
    try:
        return role_may(Role(str(role)), Permission.NOTIFICATIONS_MANAGE)
    except ValueError:
        return False


def run_screen_alerts(
    state: SqliteState,
    *,
    as_of: date,
    run: Runner,
    publish: Publish,
    now: datetime | None = None,
    allowed: Callable[[ScreenAlertRule], None] | None = None,
    run_seconds: float | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    is_session: IsSession | None = None,
) -> ScreenAlertRunSummary:
    """Run every due alert on ``as_of`` and notify about names that newly
    match, and about names that dropped out when the alert asks for it. Idempotent per alert and day. ``allowed`` may refuse an alert by
    raising: its screen starts from a universe the owner can no longer read.
    No alert starts once
    ``run_seconds`` have passed (``None``: no budget), and ``run`` bounds
    each screen. ``is_session`` moves a weekly alert off a holiday."""
    began = monotonic()
    now = now or datetime.now(UTC)
    rules = load_alerts(state)
    ran = baselines = fired = published = failed = 0
    findings: list[ScreenAlertFinding] = []
    due = [rule for rule in rules if is_due(rule, as_of, is_session=is_session)]
    with step("screens", "Running the screen alerts", total=len(due), unit="screen") as running:
        for done, rule in enumerate(due):
            running.update(done=done)
            checkpoint()  # a cancelled job stops between two screens
            if run_seconds is not None and monotonic() - began >= run_seconds:
                for missed in due[done:]:
                    failed += 1
                    _record_error(state, missed.screen_id, NOT_REACHED, None)
                _log.warning(
                    "screen_alerts.out_of_time", run_seconds=run_seconds, missed=len(due) - done
                )
                break
            try:
                if allowed is not None:
                    allowed(rule)
                tickers = sorted({str(t) for t in run(rule.spec, as_of)})
            except Exception as exc:  # one broken screen must not stop the others
                checkpoint()  # a cancel interrupts the query: that is no screen error
                failed += 1
                error = plain_error(exc)
                in_a_row = _record_error(state, rule.screen_id, error, now)
                _log.warning("screen_alerts.run_failed", screen_id=rule.screen_id, error=str(exc))
                if in_a_row == FAILURES_TO_TELL:
                    _send(publish, failing_event(rule, as_of, error), rule.screen_id)
                continue
            ran += 1
            with state.transaction():
                previous = {
                    r["ticker"]
                    for r in state.sql(
                        "SELECT ticker FROM screen_alert_matches WHERE screen_id = ?",
                        [rule.screen_id],
                    )
                }
                finding: ScreenAlertFinding | None = None
                event_id: int | None = None
                if rule.last_as_of is None:
                    baselines += 1
                else:
                    new = tuple(t for t in tickers if t not in previous)
                    dropped = (
                        tuple(sorted(previous.difference(tickers))) if rule.notify_dropped else ()
                    )
                    if new or dropped:
                        finding = ScreenAlertFinding(
                            screen_id=rule.screen_id,
                            owner_id=rule.owner_id,
                            name=rule.name,
                            as_of=as_of,
                            new=new,
                            matched=len(tickers),
                            dropped=dropped,
                        )
                        event_id = _record_event(state, finding, now)
                        if event_id is None:
                            finding = None
                _replace_matches(state, rule.screen_id, previous, tickers, as_of)
                state.execute(
                    "UPDATE screen_alerts SET last_as_of = ?, last_error = NULL, failures = 0,"
                    " last_run_at = ?, updated_at = ? WHERE screen_id = ?",
                    [as_of.isoformat(), _iso(now), _iso(now), rule.screen_id],
                )
            if finding is not None and event_id is not None:
                fired += 1
                findings.append(finding)
                if _publish(publish, finding, event_id):
                    published += 1
    summary = ScreenAlertRunSummary(
        alerts=len(rules),
        ran=ran,
        baselines=baselines,
        fired=fired,
        published=published,
        failed=failed,
        findings=tuple(findings),
    )
    _log.info("screen_alerts.run", as_of=as_of.isoformat(), **summary.as_dict())
    return summary


def finding_title(name: str, new: int, dropped: int) -> str:
    """``2 new names in Cheap``, ``1 name left Cheap``, or both in one line."""

    def names(count: int) -> str:
        return "name" if count == 1 else "names"

    if new and dropped:
        return f"{name}: {new} new {names(new)}, {dropped} left"
    if dropped:
        return f"{dropped} {names(dropped)} left {name}"
    return f"{new} new {names(new)} in {name}"


def finding_text(new: Sequence[str], dropped: Sequence[str], matched: int) -> str:
    """Which names came and went, and how many match in all."""
    parts = []
    if new:
        parts.append(f"{name_some(new)} now match.")
    if dropped:
        verb = "matches" if len(dropped) == 1 else "match"
        parts.append(f"{name_some(dropped)} no longer {verb}.")
    return " ".join([*parts, f"{matched} match in all."])


def finding_event(finding: ScreenAlertFinding, event_id: int) -> Event:
    """The notification: the owner only, one per screen and day. It opens the
    first new name's page (the first that left when none is new), which shows
    the screen and links the other names (REQ-UX-XAREA-5)."""
    first = (*finding.new, *finding.dropped)[0]
    text = finding_text(finding.new, finding.dropped, finding.matched)
    return Event(
        category="screen_alert",
        title=finding_title(finding.name, len(finding.new), len(finding.dropped)),
        body=f"{text} {RESEARCH_ONLY}",
        audience=Audience.users(finding.owner_id),
        dedupe_key=f"screen:{finding.screen_id}:{finding.as_of.isoformat()}",
        deep_link=f"/charts/{quote(first, safe='')}?alert=screen.{event_id}",
    )


def failing_event(rule: ScreenAlertRule, as_of: date, error: str) -> Event:
    """The owner's one note when an alert failed ``FAILURES_TO_TELL`` runs
    in a row, with the plain error (REQ-NOTIF-SCREEN-9)."""
    return Event(
        category="screen_alert",
        title=f"The alert on {rule.name} keeps failing",
        body=(
            f"It failed {FAILURES_TO_TELL} runs in a row. Change the screen or remove its"
            f" alert. The last error: {error.strip().rstrip('.')}."
        ),
        audience=Audience.users(rule.owner_id),
        level="warning",
        urgency="low",
        dedupe_key=f"screen_failing:{rule.screen_id}:{as_of.isoformat()}",
        deep_link=f"/screener?screen={rule.screen_id}",
    )


def plain_error(exc: Exception) -> str:
    """``exc`` as the owner reads it on the alert and in the note, which may
    leave the console by email or Telegram. A check of the screen itself
    (too many names, a deleted universe, over its time) is written for
    people. Anything else can name files and hosts, so it becomes one plain
    sentence and the raw text stays in the log."""
    from stonks.app.errors import AppError

    if isinstance(exc, KeyError) and " " in str(exc):  # a sentence, and str() adds quotes
        return str(exc.args[0])
    if isinstance(exc, AppError | ValueError) and str(exc):
        return str(exc)
    return "Stonks could not run this screen because of a problem on our side."


def _replace_matches(
    state: SqliteState, screen_id: str, previous: set[str], tickers: list[str], as_of: date
) -> None:
    current = set(tickers)
    for gone in sorted(previous - current):
        state.execute(
            "DELETE FROM screen_alert_matches WHERE screen_id = ? AND ticker = ?",
            [screen_id, gone],
        )
    for ticker in tickers:
        if ticker not in previous:
            state.execute(
                "INSERT INTO screen_alert_matches (screen_id, ticker, since) VALUES (?, ?, ?)",
                [screen_id, ticker, as_of.isoformat()],
            )


def _record_event(state: SqliteState, finding: ScreenAlertFinding, now: datetime) -> int | None:
    """Insert the event and return its id; ``None`` when that day has one."""
    cur = state.execute(
        "INSERT OR IGNORE INTO screen_alert_events (screen_id, owner_id, as_of, tickers_json,"
        " matched, created_at, dropped_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            finding.screen_id,
            finding.owner_id,
            finding.as_of.isoformat(),
            json.dumps(list(finding.new)),
            finding.matched,
            _iso(now),
            json.dumps(list(finding.dropped)),
        ],
    )
    return int(cur.lastrowid or 0) if cur.rowcount else None


def _record_error(state: SqliteState, screen_id: str, error: str, now: datetime | None) -> int:
    """``now=None``: the alert was not tried, so it keeps its place in line
    and the run does not count as a failure. Returns the failures in a row."""
    if now is None:
        state.execute(
            "UPDATE screen_alerts SET last_error = ? WHERE screen_id = ?", [error[:500], screen_id]
        )
        return 0
    state.execute(
        "UPDATE screen_alerts SET last_error = ?, updated_at = ?, last_run_at = ?,"
        " failures = failures + 1 WHERE screen_id = ?",
        [error[:500], _iso(now), _iso(now), screen_id],
    )
    rows = state.sql("SELECT failures FROM screen_alerts WHERE screen_id = ?", [screen_id])
    return int(rows[0]["failures"]) if rows else 0


def _publish(publish: Publish, finding: ScreenAlertFinding, event_id: int) -> bool:
    return _send(publish, finding_event(finding, event_id), finding.screen_id)


def _send(publish: Publish, event: Event, screen_id: str) -> bool:
    try:
        publish(event)
    except Exception as exc:  # alerting is a side channel
        _log.error("screen_alerts.publish_failed", screen_id=screen_id, error=str(exc))
        return False
    return True


def _iso(ts: datetime) -> str:
    return ts.isoformat(timespec="seconds")
