"""Deploy notices to admins (REQ-OPS-CD-29, CD-58).

With the app up a notice goes through the app's notify block (Telegram and
push to every admin). With the app down the deployer sends Telegram itself
to the cached admin roster with the bot token from the env file, and queues
the notice in ``outbox/`` so push follows once the app is back. Each notice
is delivered once: ``(deploy_id, kind)`` is remembered.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from stonks.autodeploy.app_client import AppClient, AppRefused, AppUnavailable
from stonks.autodeploy.contract import (
    OUTBOX_DIR,
    ROSTER_FILE,
    CommitRef,
    DeployNotice,
    NoticeKind,
    ResumeReport,
    Roster,
)
from stonks.autodeploy.files import read_json, read_model, write_json
from stonks.autodeploy.http import Http, HttpUnavailable

BOT_TOKEN_ENV = "STONKS_TELEGRAM_BOT_TOKEN"
SENT_FILE = "notices_sent.json"
THROTTLE_FILE = "notices_throttle.json"
_KEEP_SENT = 500


def _ref(ref: CommitRef | None) -> str:
    if ref is None:
        return "the new version"
    text = f"version {ref.sha[:7]}"
    if ref.pr:
        text += f" (#{ref.pr})"
    if ref.title:
        text += f" '{ref.title}'"
    return text


def resume_lines(report: ResumeReport | None) -> str:
    """ "Paused for the update: ... Resumed: all." (CD-58)."""
    if report is None or not report.items:
        return ""
    paused = ", ".join(item.label for item in report.items)
    missing = report.not_resumed()
    if not missing:
        resumed = "all" if report.complete else "in progress"
        return f" Paused for the update: {paused}. Resumed: {resumed}."
    lost = "; ".join(f"{item.label} ({item.reason or 'no reason given'})" for item in missing)
    return f" Paused for the update: {paused}. Did not resume: {lost}."


def notice_text(
    kind: NoticeKind,
    ref: CommitRef | None,
    reason: str | None = None,
    resume: ResumeReport | None = None,
    extra: str | None = None,
) -> str:
    what = _ref(ref)
    because = f": {reason}" if reason else "."
    texts: dict[str, str] = {
        "started": f"Stonks is updating to {what}. Back in about a minute.",
        "done": f"Stonks was updated to {what}.{resume_lines(resume)}",
        "deferred": f"The update to {what} is waiting{because} Nothing was stopped.",
        "failed": f"The update to {what} failed{because} The running version was not changed.",
        "skipped": f"{what[0].upper()}{what[1:]} was not installed{because}",
        "rolled_back": f"{what[0].upper()}{what[1:]} failed its health check{because} It was rolled back.",
        "failed_down": (
            f"Stonks is stopped. {what[0].upper()}{what[1:]} changed the database and then failed "
            f"its health check{because} Nothing trades until this is fixed."
        ),
        "paused": f"Automatic updates are paused{because}",
        "resumed": "Automatic updates are on again.",
        "deployer_fallback": f"The new deployer failed and the previous one was put back{because}",
        "app_down": f"Stonks is not answering{because} Nothing trades while it is down.",
    }
    text = texts[kind]
    if extra:
        text = f"{text} {extra}"
    return text


class Notifier:
    def __init__(
        self,
        *,
        home: Path,
        app: AppClient,
        http: Http,
        env: Callable[[], dict[str, str]],
        now: Callable[[], datetime],
    ) -> None:
        self.home = home
        self.app = app
        self.http = http
        self._env = env
        self._now = now
        self.outbox = home / OUTBOX_DIR

    # ---- delivery --------------------------------------------------------------

    def send(self, notice: DeployNotice) -> str:
        """Deliver once. Returns ``app``, ``telegram``, ``queued`` or ``duplicate``."""
        key = f"{notice.deploy_id}:{notice.kind}"
        sent = self._sent()
        if key in sent:
            return "duplicate"
        try:
            self.app.notice(notice)
            how = "app"
        except (AppUnavailable, AppRefused):
            delivered = self._telegram(notice.text)
            queued = notice.model_copy(update={"telegram_sent": delivered})
            write_json(self.outbox / f"{_safe(key)}.json", queued)
            how = "telegram" if delivered else "queued"
        sent.append(key)
        write_json(self.home / SENT_FILE, {"keys": sent[-_KEEP_SENT:]})
        return how

    def flush_outbox(self) -> int:
        """Hand queued notices to the app (push, and Telegram when the
        deployer could not send it). Returns how many went."""
        if not self.outbox.is_dir():
            return 0
        count = 0
        for path in sorted(self.outbox.glob("*.json")):
            notice = read_model(path, DeployNotice)
            if notice is None:
                path.unlink(missing_ok=True)
                continue
            try:
                self.app.notice(notice)
            except (AppUnavailable, AppRefused):
                break
            path.unlink(missing_ok=True)
            count += 1
        return count

    def refresh_roster(self) -> bool:
        try:
            roster = self.app.roster()
        except (AppUnavailable, AppRefused):
            return False
        write_json(self.home / ROSTER_FILE, roster.model_copy(update={"updated_at": self._now()}))
        return True

    def due(self, key: str, every: timedelta) -> bool:
        """For repeating notices (one per blocker every 6 h, CD-8): ``True``
        and remembered when ``key`` was not sent within ``every``."""
        path = self.home / THROTTLE_FILE
        data = read_json(path) or {}
        now = self._now()
        last = data.get(key)
        if last:
            try:
                if now - datetime.fromisoformat(last) < every:
                    return False
            except ValueError:
                pass
        data[key] = now.isoformat()
        write_json(path, data)
        return True

    # ---- direct Telegram while the app is down ----------------------------------

    def _telegram(self, text: str) -> bool:
        roster = read_model(self.home / ROSTER_FILE, Roster)
        if roster is None or not roster.admins:
            return False
        try:
            token = self._env().get(BOT_TOKEN_ENV) or os.environ.get(BOT_TOKEN_ENV)
        except OSError:
            token = None
        if not token:
            return False
        delivered = False
        for admin in roster.admins:
            try:
                resp = self.http.request(
                    "POST",
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    body={"chat_id": admin.chat_id, "text": text},
                    timeout=10,
                )
            except HttpUnavailable:
                continue
            delivered = delivered or resp.status == 200
        return delivered

    def _sent(self) -> list[str]:
        data = read_json(self.home / SENT_FILE) or {}
        keys = data.get("keys", [])
        return [str(k) for k in keys] if isinstance(keys, list) else []


def _safe(key: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in key)
