"""The Compose runner: the app as the ``api`` service of Docker Compose in
the WSL distro ``stonks`` (containers plan section 6, REQ-OPS-CD-63).

Every call is ``wsl.exe -d <distro> --cd <compose dir> --exec docker ...``
through the hidden shell (``CREATE_NO_WINDOW``). ``--exec`` runs docker
with no Linux shell between, so a ``|`` or ``{{`` in an argument is text. There is no force stop:
``stop_drained`` runs only after the app reported ``drained`` and gives it
``compose_stop_seconds`` (12 minutes, the api's ``stop_grace_period``) to
leave by itself (fix 6). The container always starts from the pointer's
``image@digest``, after ``compose run --rm migrate``.

Nothing here reads container env: the only ``docker inspect`` asks for the
restart count and state through ``--format``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    LAUNCHER_FILE,
    STOP_FILE,
    LauncherStatus,
    ReleasePointer,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.runner import AppRunner, RunnerError
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.system import Clock, RunResult, Shell

#: The env names the compose files read to pick the image
#: (``image: ${STONKS_IMAGE}:${STONKS_IMAGE_TAG}``).
IMAGE_ENV = "STONKS_IMAGE"
IMAGE_TAG_ENV = "STONKS_IMAGE_TAG"
AWAIT_ENV = "STONKS_DEPLOY_AWAIT_RELEASE"
SERVICE = "api"


def _tail(text: str, size: int = 300) -> str:
    text = text.strip()
    return text[-size:] if len(text) > size else text


class WslDocker:
    """Builds and runs ``docker`` and ``docker compose`` commands in the
    distro, never through a shell. Values passed with ``env`` go on the command line through
    ``env NAME=VALUE``: Windows variables do not reach WSL by themselves.
    Only image names and ids are passed, never a secret."""

    def __init__(self, shell: Shell, settings: DeploySettings, wsl: str = "wsl.exe") -> None:
        self.shell = shell
        self.s = settings
        self.wsl = wsl

    def _prefix(self) -> list[str]:
        return [self.wsl, "-d", self.s.wsl_distro, "--cd", self.s.compose_dir, "--exec"]

    def docker_args(self, args: Sequence[str], env: dict[str, str] | None = None) -> list[str]:
        head = self._prefix()
        if env:
            head += ["env", *(f"{k}={v}" for k, v in sorted(env.items()))]
        return [*head, "docker", *args]

    def compose_args(self, args: Sequence[str], env: dict[str, str] | None = None) -> list[str]:
        files: list[str] = []
        for name in self.s.compose_files:
            files += ["-f", name]
        return self.docker_args(["compose", "-p", self.s.compose_project, *files, *args], env)

    def docker(
        self, args: Sequence[str], *, timeout: float, env: dict[str, str] | None = None
    ) -> RunResult:
        return self.shell.run(self.docker_args(args, env), timeout=timeout)

    def compose(
        self, args: Sequence[str], *, timeout: float, env: dict[str, str] | None = None
    ) -> RunResult:
        return self.shell.run(self.compose_args(args, env), timeout=timeout)


def image_env(pointer: ReleasePointer) -> dict[str, str]:
    """``STONKS_IMAGE`` and ``STONKS_IMAGE_TAG`` that make Compose run
    ``<repo>:sha-<sha>@<digest>`` (a tag plus digest: Docker checks the
    digest and ignores the tag)."""
    if not pointer.image or not pointer.digest:
        raise RunnerError(f"release {pointer.sha[:7]} has no verified image digest")
    env = {IMAGE_ENV: pointer.image, IMAGE_TAG_ENV: f"sha-{pointer.sha}@{pointer.digest}"}
    # The app holds parked work until the deployer's gate passed (CD-62).
    env[AWAIT_ENV] = pointer.await_release or ""
    return env


class ComposeRunner(AppRunner):
    exits_by_itself = False

    def __init__(
        self,
        *,
        home: Path,
        shell: Shell,
        clock: Clock,
        settings: DeploySettings,
        docker: WslDocker | None = None,
    ) -> None:
        self.home = home
        self.clock = clock
        self.s = settings
        self.docker = docker or WslDocker(shell, settings)

    # ---- launcher status (the gate reads it like run-app.ps1's) -------------------

    def _stored(self) -> LauncherStatus | None:
        return read_model(self.home / LAUNCHER_FILE, LauncherStatus)

    def _write(self, phase: str, sha: str | None, count: int, code: int | None = None) -> None:
        write_json(
            self.home / LAUNCHER_FILE,
            LauncherStatus(
                phase=phase,  # type: ignore[arg-type]
                sha=sha,
                start_count=count,
                last_exit_code=code,
                at=self.clock.now(),
            ),
        )

    def _container(self) -> dict | None:
        """The api container from ``compose ps --format json``, or ``None``."""
        result = self.docker.compose(["ps", "--all", "--format", "json", SERVICE], timeout=60)
        if not result.ok:
            raise RunnerError(f"compose ps failed: {_tail(result.stderr)}")
        rows: list[dict] = []
        text = result.stdout.strip()
        if not text:
            return None
        try:
            data = json.loads(text)
            rows = data if isinstance(data, list) else [data]
        except ValueError:
            # Newer Compose prints one JSON object per line.
            for line in text.splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        for row in rows:
            if isinstance(row, dict) and row.get("Service", SERVICE) == SERVICE:
                return row
        return None

    def _restarts(self, container_id: str) -> int:
        result = self.docker.docker(
            ["inspect", "--format", "{{.RestartCount}}", container_id], timeout=60
        )
        try:
            return int(result.stdout.strip()) if result.ok else 0
        except ValueError:
            return 0

    def live_status(self) -> LauncherStatus | None:
        """What ``start`` recorded, plus Docker's own restarts of the
        container since: a restart during the gate counts as a crash."""
        stored = self._stored()
        if stored is None or stored.phase != "serving":
            return stored
        try:
            row = self._container()
        except RunnerError:
            return stored
        if row is None:
            return stored.model_copy(update={"phase": "exited"})
        restarts = self._restarts(str(row.get("ID") or row.get("Name") or ""))
        state = str(row.get("State", "")).lower()
        update: dict = {"start_count": stored.start_count + restarts}
        if state in ("exited", "dead"):
            update["phase"] = "exited"
            update["last_exit_code"] = row.get("ExitCode")
        elif state == "restarting":
            update["phase"] = "backoff"
        return stored.model_copy(update=update)

    # ---- AppRunner -------------------------------------------------------------------

    def current(self) -> ReleasePointer:
        pointer = read_model(self.home / CURRENT_POINTER, ReleasePointer)
        if pointer is None:
            raise RunnerError("no current release is recorded")
        return pointer

    def running(self) -> bool:
        row = self._container()
        return row is not None and str(row.get("State", "")).lower() in ("running", "restarting")

    def start(self) -> None:
        """Migrate, then start the api from the current pointer's digest and
        wait for its health check. Refused while ``control/stop`` is set."""
        if (self.home / STOP_FILE).exists():
            raise RunnerError("control/stop is set: the app stays down")
        pointer = self.current()
        env = image_env(pointer)
        stored = self._stored()
        count = (stored.start_count if stored is not None else 0) + 1
        self._write("db_init", pointer.sha, count)
        migrated = self.docker.compose(
            ["run", "--rm", "--no-deps", "migrate"], env=env, timeout=self.s.db_init_timeout_seconds
        )
        if not migrated.ok:
            self._write("exited", pointer.sha, count, migrated.code or 1)
            raise RunnerError(f"migrate failed: {_tail(migrated.stderr or migrated.stdout)}")
        started = self.docker.compose(
            ["up", "-d", "--no-deps", "--wait", SERVICE],
            env=env,
            timeout=self.s.db_init_timeout_seconds + self.s.health_timeout_seconds,
        )
        if not started.ok:
            self._write("exited", pointer.sha, count, started.code or 1)
            raise RunnerError(f"compose up failed: {_tail(started.stderr or started.stdout)}")
        self._write("serving", pointer.sha, count)

    def stop_drained(self) -> None:
        """``compose stop -t 720 api``: the drained app leaves at once on
        SIGTERM. Never called before ``drained``."""
        pointer = read_model(self.home / CURRENT_POINTER, ReleasePointer)
        env = image_env(pointer) if pointer is not None and pointer.digest else None
        seconds = self.s.compose_stop_seconds
        result = self.docker.compose(
            ["stop", "-t", str(seconds), SERVICE], env=env, timeout=seconds + 120
        )
        if not result.ok:
            raise RunnerError(f"compose stop failed: {_tail(result.stderr or result.stdout)}")
        stored = self._stored()
        # No exit code: code 0 means "stopped by the owner" to the deployer,
        # which then starts nothing (swap.start_if_needed).
        self._write(
            "exited",
            stored.sha if stored else (pointer.sha if pointer else None),
            stored.start_count if stored else 0,
            None,
        )

    def hold_down(self, reason: str) -> None:
        """A crashing release after a migration: Docker's restart policy
        would start it again, so the container is stopped. It answers no
        health check, so there is nothing to drain."""
        self.stop_drained()

    def force_stop(self, reason: str) -> None:
        raise RunnerError("the Compose runner never stops the app without its drain")

    def run_cli(self, pointer: ReleasePointer, args: Sequence[str], timeout: float) -> RunResult:
        """A one-off ``stonks`` command in a fresh api container of
        ``pointer``'s image, with the data volume and no port (restore)."""
        return self.docker.compose(
            ["run", "--rm", "--no-deps", SERVICE, "stonks", *args],
            env=image_env(pointer),
            timeout=timeout,
        )
