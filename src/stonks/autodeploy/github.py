"""What GitHub says: the ``main`` head (``git ls-remote``) and the check runs
of one commit (the public checks API with ETags and backoff).

Only public data is read (REQ-OPS-CD-1, CD-7). A rate limit or an outage
never raises past :class:`GitHubBusy`; the agent waits and keeps the app
running.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from stonks.autodeploy.http import Http, HttpUnavailable
from stonks.autodeploy.system import Clock, Shell


class GitHubBusy(RuntimeError):
    """GitHub cannot answer now; try again after ``retry_at``."""

    def __init__(self, message: str, retry_at: datetime) -> None:
        super().__init__(message)
        self.retry_at = retry_at


class RemoteHead:
    """``git ls-remote <repo> refs/heads/<branch>`` (no API, no token)."""

    def __init__(self, shell: Shell, repo_url: str, branch: str = "main") -> None:
        self._shell = shell
        self._url = repo_url
        self._ref = f"refs/heads/{branch}"

    def head(self) -> str:
        result = self._shell.run(["git", "ls-remote", self._url, self._ref], timeout=60)
        if not result.ok:
            raise HttpUnavailable(f"git ls-remote failed: {result.stderr.strip()[:200]}")
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == self._ref:
                return parts[0]
        raise HttpUnavailable(f"{self._ref} not found on the remote")


@dataclass
class CheckRun:
    name: str
    status: str  # queued, in_progress, completed
    conclusion: str | None  # success, failure, cancelled, timed_out, skipped, ...
    run_id: int = 0
    url: str | None = None

    @property
    def state(self) -> str:
        """``success``, ``failure`` or ``pending``."""
        if self.status != "completed":
            return "pending"
        return "success" if self.conclusion == "success" else "failure"


@dataclass
class _Cached:
    etag: str
    runs: dict[str, CheckRun]


@dataclass
class ChecksClient:
    """``GET /repos/{repo}/commits/{sha}/check-runs``, one call per poll.

    A 304 answer to ``If-None-Match`` costs no rate limit. Errors back off
    from 1 minute, doubling to 30 minutes; a rate limit waits for its reset.
    """

    http: Http
    clock: Clock
    repo: str
    api: str = "https://api.github.com"
    token: str | None = None
    _cache: dict[str, _Cached] = field(default_factory=dict)
    _failures: int = 0
    retry_at: datetime | None = None

    def runs(self, sha: str) -> dict[str, CheckRun]:
        now = self.clock.now()
        if self.retry_at is not None and now < self.retry_at:
            raise GitHubBusy(f"GitHub paused until {self.retry_at:%H:%M}", self.retry_at)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        cached = self._cache.get(sha)
        if cached is not None:
            headers["If-None-Match"] = cached.etag
        url = f"{self.api}/repos/{self.repo}/commits/{sha}/check-runs?per_page=100"
        try:
            resp = self.http.request("GET", url, headers=headers, timeout=15)
        except HttpUnavailable as exc:
            raise self._backoff(now, f"GitHub unreachable: {exc}") from None
        if resp.status == 304 and cached is not None:
            self._ok()
            return dict(cached.runs)
        if resp.status in (403, 429):
            remaining = resp.header("X-RateLimit-Remaining")
            reset = resp.header("X-RateLimit-Reset")
            retry_after = resp.header("Retry-After")
            if retry_after and retry_after.isdigit():
                self.retry_at = now + timedelta(seconds=int(retry_after))
            elif remaining == "0" and reset and reset.isdigit():
                self.retry_at = datetime.fromtimestamp(int(reset), UTC)
            else:
                return self._raise_backoff(now, f"GitHub refused ({resp.status})")
            raise GitHubBusy("GitHub rate limit reached", self.retry_at)
        if resp.status != 200:
            return self._raise_backoff(now, f"GitHub answered {resp.status}")
        try:
            payload = resp.json() or {}
            items = payload.get("check_runs", [])
        except ValueError:
            return self._raise_backoff(now, "GitHub sent an unreadable answer")
        runs: dict[str, CheckRun] = {}
        for item in items:
            run = CheckRun(
                name=str(item.get("name", "")),
                status=str(item.get("status", "")),
                conclusion=item.get("conclusion"),
                run_id=int(item.get("id") or 0),
                url=item.get("html_url"),
            )
            # A re-run reports a second check run of the same name: the
            # newest (highest id) wins.
            if run.name not in runs or run.run_id > runs[run.name].run_id:
                runs[run.name] = run
        etag = resp.header("ETag")
        if etag:
            self._cache[sha] = _Cached(etag, runs)
        self._ok()
        return dict(runs)

    def forget(self, sha: str) -> None:
        self._cache.pop(sha, None)

    def _ok(self) -> None:
        self._failures = 0
        self.retry_at = None

    def _backoff(self, now: datetime, message: str) -> GitHubBusy:
        self._failures += 1
        delay = min(60 * 2 ** (self._failures - 1), 1800)
        self.retry_at = now + timedelta(seconds=delay)
        return GitHubBusy(message, self.retry_at)

    def _raise_backoff(self, now: datetime, message: str):
        raise self._backoff(now, message)
