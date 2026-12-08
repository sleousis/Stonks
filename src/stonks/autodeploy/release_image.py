"""The image release source: the Compose runner's twin of
:class:`~stonks.autodeploy.release.ReleaseBuilder` (containers plan
section 6, REQ-OPS-CD-64).

CI pushes every green ``main`` commit as ``<image_repo>:sha-<full sha>``
(docs/images.md). For a deploy this pulls that tag in the distro, takes the
digest the registry gave it, checks the image was built from that very
commit (its ``STONKS_GIT_SHA``), verifies the provenance attestation with
``gh`` and records ``images/<sha>.json``. From then on the release is
named by digest only: a tag that moves later changes nothing. Migrations
come from the mirror's tree at that commit, as for a release folder.
"""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path

from stonks.autodeploy.contract import (
    IMAGES_DIR,
    Migrations,
    ReleaseInfo,
    ReleasePointer,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.release import LAKE_MIGRATIONS, STATE_MIGRATIONS, BuildFailed, Mirror
from stonks.autodeploy.runner_compose import WslDocker
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.system import Clock, Shell

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
GIT_SHA_ENV = "STONKS_GIT_SHA"


def _tail(text: str, size: int = 300) -> str:
    text = text.strip()
    return text[-size:] if len(text) > size else text


def repo_digest(repo_digests: list[str], repo: str) -> str | None:
    """The ``sha256:...`` of ``repo`` among ``RepoDigests``."""
    for entry in repo_digests:
        name, _, digest = str(entry).partition("@")
        if name.lower() == repo.lower() and _DIGEST.match(digest):
            return digest
    return None


class ImageReleaseSource:
    """Pull, check and record one image per commit. Raises
    :class:`BuildFailed` like the folder builder, so the pipeline treats a
    missing or wrong image as a failed build: the running app is untouched."""

    def __init__(
        self,
        *,
        home: Path,
        mirror: Mirror,
        shell: Shell,
        clock: Clock,
        settings: DeploySettings,
        docker: WslDocker | None = None,
        gh: str = "gh",
    ) -> None:
        self.root = home / IMAGES_DIR
        self.mirror = mirror
        self.shell = shell
        self.clock = clock
        self.s = settings
        self.repo = settings.image_repo.lower()
        self.docker = docker or WslDocker(shell, settings)
        self.gh = gh

    def tag_for(self, sha: str) -> str:
        return f"{self.repo}:sha-{sha}"

    def path_for(self, sha: str) -> Path:
        return self.root / f"{sha}.json"

    def built(self, sha: str) -> ReleaseInfo | None:
        info = read_model(self.path_for(sha), ReleaseInfo)
        if info is None or info.sha != sha or not info.digest or not info.image:
            return None
        return info

    def build(self, sha: str) -> ReleaseInfo:
        done = self.built(sha)
        if done is not None:
            return done
        if not _SHA.match(sha):
            raise BuildFailed(f"not a full commit sha: {sha[:12]}")
        tag = self.tag_for(sha)
        pulled = self.docker.docker(["pull", "--quiet", tag], timeout=1800)
        if not pulled.ok:
            raise BuildFailed(
                f"the image {tag} could not be pulled (CI may not have pushed it yet): "
                f"{_tail(pulled.stderr or pulled.stdout)}"
            )
        digest, built_from = self._inspect(tag)
        if built_from != sha:
            raise BuildFailed(
                f"{tag} was built from {built_from[:7] or 'an unknown commit'}, not {sha[:7]}"
            )
        self._attest(digest)
        details = self.mirror.details(sha)
        info = ReleaseInfo(
            sha=sha,
            pr=details.pr,
            title=details.title,
            built_at=self.clock.now(),
            migrations=self.migrations(sha),
            console_built=True,
            image=self.repo,
            digest=digest,
        )
        write_json(self.path_for(sha), info)
        return info

    def _inspect(self, tag: str) -> tuple[str, str]:
        """The registry digest and the commit the image says it was built
        from. Only these two fields are read (no container, no env)."""
        result = self.docker.docker(
            [
                "image",
                "inspect",
                "--format",
                "{{json .RepoDigests}}|{{json .Config.Env}}",
                tag,
            ],
            timeout=60,
        )
        if not result.ok:
            raise BuildFailed(f"docker image inspect failed: {_tail(result.stderr)}")
        digests_text, _, env_text = result.stdout.strip().partition("|")
        try:
            digests = json.loads(digests_text) or []
            env = json.loads(env_text) or []
        except ValueError as exc:
            raise BuildFailed(f"docker image inspect gave unreadable output: {exc}") from exc
        digest = repo_digest([str(d) for d in digests], self.repo)
        if digest is None:
            raise BuildFailed(f"{tag} has no registry digest for {self.repo}")
        built_from = ""
        for item in env:
            name, _, value = str(item).partition("=")
            if name == GIT_SHA_ENV:
                built_from = value.strip()
        return digest, built_from

    def _attest(self, digest: str) -> None:
        if self.s.image_attestation == "off":
            return
        owner = self.s.github_repo.split("/", 1)[0]
        result = self.shell.run(
            [
                self.gh,
                "attestation",
                "verify",
                f"oci://{self.repo}@{digest}",
                "--owner",
                owner,
            ],
            timeout=300,
        )
        if not result.ok:
            raise BuildFailed(
                f"the provenance attestation of {self.repo}@{digest[:19]} did not verify: "
                f"{_tail(result.stderr or result.stdout)}"
            )

    def migrations(self, sha: str) -> Migrations:
        def stems(folder: Path) -> list[str]:
            names = self.mirror.list_files(sha, folder.as_posix())
            return sorted(Path(n).stem for n in names if Path(n).suffix in (".sql", ".py"))

        return Migrations(state=stems(STATE_MIGRATIONS), lake=stems(LAKE_MIGRATIONS))

    def pointer(self, info: ReleaseInfo) -> ReleasePointer:
        return ReleasePointer(
            sha=info.sha,
            path=f"{info.image}@{info.digest}",
            migrations=info.migrations,
            pr=info.pr,
            title=info.title,
            image=info.image,
            digest=info.digest,
        )

    def prune(self, keep: set[str], keep_count: int) -> list[str]:
        """Forget old image records and remove their local images. The
        registry keeps them (30 days, tools/ghcr_retention.py), so a later
        rollback pulls again."""
        if not self.root.is_dir():
            return []
        records = sorted(
            (info for p in self.root.glob("*.json") if (info := read_model(p, ReleaseInfo))),
            key=lambda i: i.built_at,
            reverse=True,
        )
        kept = 0
        removed: list[str] = []
        for info in records:
            if info.sha in keep:
                continue
            if kept < keep_count:
                kept += 1
                continue
            if info.digest:
                with contextlib.suppress(Exception):
                    self.docker.docker(["image", "rm", f"{info.image}@{info.digest}"], timeout=120)
            self.path_for(info.sha).unlink(missing_ok=True)
            removed.append(info.sha)
        return removed
