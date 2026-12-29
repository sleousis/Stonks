"""The deployer's calls to the running app with the deploy machine token
(docs/design/auto-deploy.md section 8). No answer within 10 s from a
running app counts as busy (REQ-OPS-CD-9)."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from stonks.autodeploy.contract import (
    BannerRequest,
    DeployAuditRecord,
    DeployNotice,
    DrainRequest,
    DrainStatus,
    Readiness,
    ResumeReport,
    Roster,
)
from stonks.autodeploy.http import Http, HttpResponse, HttpUnavailable
from stonks.autodeploy.system import Clock


class AppUnavailable(RuntimeError):
    """The app did not answer, or answered with an error."""


class AppRefused(RuntimeError):
    """The app answered 409: it cannot do that now (a tick is due, ...)."""

    def __init__(self, message: str, status: DrainStatus | None = None) -> None:
        super().__init__(message)
        self.status = status


class BackupFailed(RuntimeError):
    pass


class AppClient:
    def __init__(self, http: Http, base_url: str, token: str | None, timeout: float = 10.0) -> None:
        self.http = http
        self.base = base_url.rstrip("/")
        self._token = token
        self.timeout = timeout

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    # ---- plumbing -----------------------------------------------------------

    def _call(
        self, method: str, path: str, body: Any = None, timeout: float | None = None
    ) -> HttpResponse:
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            return self.http.request(
                method,
                f"{self.base}{path}",
                headers=headers,
                body=body,
                timeout=timeout or self.timeout,
            )
        except HttpUnavailable as exc:
            raise AppUnavailable(f"the app did not answer {path}: {exc}") from None

    def _ok(self, resp: HttpResponse, path: str) -> Any:
        if resp.status == 409:
            raise AppRefused(_detail(resp) or f"{path} refused", _drain_or_none(resp))
        if resp.status >= 300:
            raise AppUnavailable(f"{path} answered {resp.status}: {_detail(resp)}")
        try:
            return resp.json()
        except ValueError:
            raise AppUnavailable(f"{path} sent an unreadable answer") from None

    def _get(self, path: str) -> Any:
        return self._ok(self._call("GET", path), path)

    def _post(self, path: str, body: Any = None, timeout: float | None = None) -> Any:
        return self._ok(self._call("POST", path, body if body is not None else {}, timeout), path)

    # ---- calls ----------------------------------------------------------------

    def health(self) -> bool:
        """``/api/health`` answers 200 (no token needed)."""
        try:
            resp = self.http.request("GET", f"{self.base}/api/health", timeout=5)
        except HttpUnavailable:
            return False
        return resp.status == 200

    def readiness(self) -> Readiness:
        return _parse(Readiness, self._get("/api/deploy/readiness"), "readiness")

    def drain(self, request: DrainRequest) -> DrainStatus:
        return _parse(
            DrainStatus, self._post("/api/ops/drain", request.model_dump(mode="json")), "drain"
        )

    def drain_status(self) -> DrainStatus | None:
        resp = self._call("GET", "/api/ops/drain")
        if resp.status in (204, 404):
            return None
        data = self._ok(resp, "/api/ops/drain")
        return None if data is None else _parse(DrainStatus, data, "drain")

    def drain_cancel(self, reason: str) -> None:
        with contextlib.suppress(AppRefused):  # no drain to cancel
            self._post("/api/ops/drain/cancel", {"reason": reason})

    def drain_exit(self) -> None:
        self._post("/api/ops/drain/exit")

    def drain_release(self, deploy_id: str) -> None:
        self._post("/api/ops/drain/release", {"deploy_id": deploy_id})

    def resume_report(self) -> ResumeReport | None:
        resp = self._call("GET", "/api/ops/drain/resume-report")
        if resp.status in (204, 404):
            return None
        return _parse(ResumeReport, self._ok(resp, "resume-report"), "resume report")

    def notice(self, notice: DeployNotice) -> None:
        self._post("/api/deploy/notice", notice.model_dump(mode="json"))

    def audit(self, record: DeployAuditRecord) -> None:
        self._post("/api/deploy/audit", record.model_dump(mode="json"))

    def banner(self, eta_seconds: int, text: str | None = None) -> None:
        self._post(
            "/api/deploy/banner", BannerRequest(eta_seconds=eta_seconds, text=text).model_dump()
        )

    def roster(self) -> Roster:
        return _parse(Roster, self._get("/api/deploy/roster"), "roster")

    def prepare_backup(
        self,
        clock: Clock,
        *,
        timeout_s: float,
        stall_s: float,
        on_wait: Callable[[], None] | None = None,
    ) -> bool:
        """Have the running app make the slow part of the next backup before
        it is drained, and wait for it (REQ-OPS-CD-18). ``False`` when the app
        is a release from before this existed. Raises :class:`BackupFailed`."""
        path = "/api/deploy/backup/prepare"
        try:
            resp = self._call("POST", path, {})
            if resp.status in (404, 405):
                return False
            job = self._ok(resp, path)
            job_id = str(job["id"])
        except (AppUnavailable, AppRefused, KeyError, TypeError) as exc:
            raise BackupFailed(f"the backup could not be prepared: {exc}") from None
        self._wait_for(
            clock, job_id, job, "preparing the backup", timeout_s, stall_s, on_wait=on_wait
        )
        return True

    def backup(
        self,
        clock: Clock,
        *,
        drain_id: str | None,
        timeout_s: float,
        stall_s: float | None = None,
        on_wait: Callable[[], None] | None = None,
        verify: Callable[[str, Callable[[], None]], None] | None = None,
    ) -> str:
        """Take a backup through the app's deploy routes (the one job a
        drained app still starts), wait for it, verify it; returns the backup
        id (REQ-OPS-CD-18). Raises :class:`BackupFailed`. Every status call
        keeps the drained app drained while the backup runs (finding 3).

        Every backup job checks the backup before it stores it. An app that
        says when its job last moved (``progress_at``, 2026-12-14 on) confirms
        that check at once. An older one verifies again inside the request
        and is cut at its request budget (120 s) on a large lake (2026-12-15),
        so ``verify(backup_id, keep_drained)`` checks the stored backup
        instead, out of band; ``keep_drained`` asks for the job, which keeps
        the drained app drained meanwhile."""
        try:
            job = self._post("/api/deploy/backup")
            job_id = str(job["id"])
        except (AppUnavailable, AppRefused, KeyError, TypeError) as exc:
            raise BackupFailed(f"the backup could not start: {exc}") from None
        job = self._wait_for(clock, job_id, job, "the backup", timeout_s, stall_s, on_wait=on_wait)
        try:
            backup_id = job.get("backup_id")
            if backup_id is None:
                backup_id = self._get(f"/api/deploy/backup/{job_id}").get("backup_id")
            if not backup_id:
                raise KeyError("backup_id")
            if verify is not None and not _confirms_at_once(job):
                verify(str(backup_id), lambda: self._keep_drained(job_id, on_wait))
                return str(backup_id)
            verdict = self._post(f"/api/deploy/backup/{job_id}/verify", timeout=timeout_s)
        except (AppUnavailable, AppRefused, KeyError, TypeError) as exc:
            raise BackupFailed(f"the backup could not be verified: {exc}") from None
        if not verdict.get("ok"):
            problems = "; ".join(verdict.get("problems") or [])[:300]
            raise BackupFailed(f"backup {backup_id} failed verification: {problems}")
        return str(backup_id)

    def _keep_drained(self, job_id: str, on_wait: Callable[[], None] | None) -> None:
        """Ask for the backup job: the app renews its drain on every ask."""
        with contextlib.suppress(AppUnavailable, AppRefused):
            self._get(f"/api/deploy/backup/{job_id}")
        if on_wait is not None:
            on_wait()

    def _wait_for(
        self,
        clock: Clock,
        job_id: str,
        job: dict[str, Any],
        what: str,
        timeout_s: float,
        stall_s: float | None,
        *,
        on_wait: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Wait for a backup job and return its last state. It is judged by
        its progress: one that moved within ``stall_s`` may go on, up to
        ``timeout_s``. An app that does not say how far the job is (an older
        release) is held to ``timeout_s`` alone. ``on_wait`` is called about
        once a minute."""
        waited = moved_at = told_at = 0.0
        marker = _progress_of(job)
        says_progress = "progress_at" in job
        while True:
            status = str(job.get("status", "queued"))
            if status == "succeeded":
                return job
            if status == "failed":
                raise BackupFailed(f"{what} failed: {job.get('error') or 'no reason given'}")
            if status in ("cancelled", "interrupted"):
                raise BackupFailed(f"{what} ended {status}")
            if stall_s is not None and says_progress and waited - moved_at >= stall_s:
                raise BackupFailed(f"{what} made no progress for {round(stall_s / 60)} min")
            if waited >= timeout_s:
                raise BackupFailed(f"{what} did not finish within {int(timeout_s)} s")
            clock.sleep(5)
            waited += 5
            if on_wait is not None and waited - told_at >= 60:
                told_at = waited
                on_wait()
            try:
                job = self._get(f"/api/deploy/backup/{job_id}")
            except AppUnavailable:
                continue
            except AppRefused as exc:
                raise BackupFailed(f"the backup status was refused: {exc}") from None
            says_progress = "progress_at" in job
            if _progress_of(job) != marker:
                marker, moved_at = _progress_of(job), waited


def _confirms_at_once(job: dict[str, Any]) -> bool:
    """The app's verify answers from its job's own check, without reading
    the backup again: the same release (#330) added ``progress_at``."""
    return "progress_at" in job


def _progress_of(job: dict[str, Any]) -> tuple[Any, Any]:
    return job.get("status"), job.get("progress_at")


def _parse(model, data: Any, what: str):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise AppUnavailable(
            f"the app's {what} answer does not match the contract: {exc}"
        ) from None


def _detail(resp: HttpResponse) -> str:
    try:
        data = resp.json()
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    text = str(data.get("detail") or data.get("title") or "")[:300]
    # Which fields were wrong, as stonks.api_http.problem_text lists them.
    errors = data.get("errors")
    listed = [
        f"{'.'.join(str(p) for p in e['loc'])}: {str(e['msg'])[:300]}"
        for e in (errors if isinstance(errors, list) else [])[:10]
        if isinstance(e, dict) and isinstance(e.get("loc"), list) and e.get("msg")
    ]
    return f"{text} [{'; '.join(listed)}]" if listed else text


def _drain_or_none(resp: HttpResponse) -> DrainStatus | None:
    try:
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("drain"), dict):
            data = data["drain"]
        return DrainStatus.model_validate(data)
    except (ValueError, ValidationError):
        return None
