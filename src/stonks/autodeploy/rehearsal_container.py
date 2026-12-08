"""The rehearsal of an image before any downtime (REQ-OPS-CD-17 under the
Compose runner, containers plan section 6 step 2, REQ-OPS-CD-65).

The new image runs in its own container on a scratch Docker volume: the
state DB of the newest finished backup is copied in (read only from the
backups folder), ``stonks db init`` applies the release's migrations to
that copy, and ``stonks serve`` must answer ``/api/health`` on the scratch
port within the time limit with this sha. The container gets no env file,
so no secret; the backfill is off. The live volume is never mounted. The
scratch container and volume are removed afterwards: stopping it loses
nothing.
"""

from __future__ import annotations

import contextlib
import re

from stonks.autodeploy.contract import REHEARSAL_ENV, RELEASE_SHA_ENV, ReleasePointer
from stonks.autodeploy.http import Http, HttpUnavailable
from stonks.autodeploy.rehearsal import RehearsalResult, _rehearsal_sha, free_port
from stonks.autodeploy.release_image import ImageReleaseSource
from stonks.autodeploy.runner_compose import WslDocker
from stonks.autodeploy.system import Clock

_SAFE = re.compile(r"^[0-9a-f]{7,40}$")

#: Copies ``state/state.sqlite`` of the newest backup that has a manifest
#: into ``/data``. Runs in the image's own Python, so the PC needs nothing.
COPY_LATEST_STATE = (
    "import pathlib,shutil;"
    "b=pathlib.Path('/backups');"
    "c=[d/'state'/'state.sqlite' for d in b.iterdir() if (d/'manifest.json').is_file()"
    " and (d/'state'/'state.sqlite').is_file()] if b.is_dir() else [];"
    "c.sort(key=lambda p:p.stat().st_mtime);"
    "c and shutil.copy2(c[-1],'/data/state.sqlite');"
    "print('copied' if c else 'fresh')"
)


def _tail(text: str, size: int = 300) -> str:
    text = text.strip()
    return text[-size:] if len(text) > size else text


class ContainerRehearsal:
    def __init__(
        self,
        *,
        docker: WslDocker,
        source: ImageReleaseSource,
        clock: Clock,
        http: Http,
        backups_dir: str,
        port: int = 8011,
        timeout_seconds: int = 60,
    ) -> None:
        self.docker = docker
        self.source = source
        self.clock = clock
        self.http = http
        self.backups = backups_dir
        self.port = port
        self.timeout = timeout_seconds

    def _env(self, sha: str) -> list[str]:
        env = {
            "STONKS_DATA_DIR": "/data",
            REHEARSAL_ENV: "1",
            RELEASE_SHA_ENV: sha,
            "STONKS_BACKFILL_IN_APP": "false",
            "STONKS_BACKFILL_AUTO_START": "false",
            "TZ": "Europe/Berlin",
        }
        out: list[str] = []
        for key, value in env.items():
            out += ["-e", f"{key}={value}"]
        return out

    def run(self, release: object, sha: str) -> RehearsalResult:
        """``release`` is ignored (the pipeline passes the pointer's path);
        the image comes from the verified record of ``sha``."""
        info = self.source.built(sha)
        if info is None:
            return RehearsalResult(False, f"no verified image for {sha[:7]}")
        if not _SAFE.match(sha):
            return RehearsalResult(False, "not a commit sha")
        ref = ReleasePointer(sha=sha, path="", image=info.image, digest=info.digest).image_ref()
        assert ref is not None
        name = f"stonks-rehearsal-{sha[:12]}"
        try:
            return self._run(ref, name, sha)
        finally:
            # Scratch container and scratch volume: nothing of value in them.
            with contextlib.suppress(Exception):
                self.docker.docker(["stop", "-t", "30", name], timeout=120)
            with contextlib.suppress(Exception):
                self.docker.docker(["rm", name], timeout=120)
            with contextlib.suppress(Exception):
                self.docker.docker(["volume", "rm", name], timeout=120)

    def _run(self, ref: str, name: str, sha: str) -> RehearsalResult:
        made = self.docker.docker(["volume", "create", name], timeout=120)
        if not made.ok:
            return RehearsalResult(False, f"no scratch volume: {_tail(made.stderr)}")
        mounts = ["-v", f"{name}:/data", "-v", f"{self.backups}:/backups:ro"]
        copied = self.docker.docker(
            ["run", "--rm", "--init", *mounts, ref, "python", "-c", COPY_LATEST_STATE],
            timeout=600,
        )
        if not copied.ok:
            return RehearsalResult(False, f"the state copy failed: {_tail(copied.stderr)}")
        used_backup = "copied" in copied.stdout
        init = self.docker.docker(
            ["run", "--rm", "--init", "-v", f"{name}:/data", *self._env(sha), ref]
            + ["stonks", "db", "init"],
            timeout=600,
        )
        if not init.ok:
            return RehearsalResult(
                False,
                f"migrations failed on a copy of the state: {_tail(init.stderr or init.stdout)}",
                used_backup,
            )
        port = free_port(self.port)
        started = self.docker.docker(
            [
                "run",
                "-d",
                "--init",
                "--name",
                name,
                "-p",
                f"127.0.0.1:{port}:8000",
                "-v",
                f"{name}:/data",
                *self._env(sha),
                ref,
                "stonks",
                "serve",
                "--host",
                "0.0.0.0",
                "--port",
                "8000",
            ],
            timeout=300,
        )
        if not started.ok:
            return RehearsalResult(
                False, f"the image did not start: {_tail(started.stderr)}", used_backup
            )
        waited = 0.0
        while waited < self.timeout:
            try:
                resp = self.http.request("GET", f"http://127.0.0.1:{port}/api/health", timeout=5)
                if resp.status == 200:
                    answered = _rehearsal_sha(resp)
                    if answered is not None and answered != sha:
                        return RehearsalResult(
                            False, f"another process answered on port {port}", used_backup
                        )
                    return RehearsalResult(True, None, used_backup)
            except HttpUnavailable:
                pass
            self.clock.sleep(2)
            waited += 2
        return RehearsalResult(
            False, f"the image did not answer /api/health within {self.timeout} s", used_backup
        )
