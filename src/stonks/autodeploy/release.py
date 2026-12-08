"""The mirror of the repository and the release folders (REQ-OPS-CD-13,
CD-14, CD-15).

Each commit is built into ``releases/<sha>`` while the running app keeps
serving: the source from ``git archive`` (plain files, no worktree link),
``uv sync --frozen --no-dev``, then the console under the shared heavy
lock at below-normal priority. ``RELEASE.json`` is written last, so a folder
without it is an unfinished build. A release holds no secret and no data.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from stonks.autodeploy.contract import (
    RELEASE_INFO_FILE,
    RELEASES_DIR,
    Migrations,
    ReleaseInfo,
    ReleasePointer,
)
from stonks.autodeploy.files import UnsafeDelete, read_model, remove_tree, write_json
from stonks.autodeploy.guards import heavy_lock
from stonks.autodeploy.system import Clock, Shell

STATE_MIGRATIONS = Path("src/stonks/store/migrations_sqlite")
LAKE_MIGRATIONS = Path("src/stonks/store/migrations_duckdb")
_PR = re.compile(r"\(#(\d+)\)\s*$")


class BuildFailed(RuntimeError):
    """A build step failed; the running app is untouched."""


@dataclass
class CommitDetails:
    sha: str
    title: str
    pr: int | None
    committed_at: datetime | None


class Mirror:
    """A bare clone in the deploy home, fetched on every poll that saw a
    new head."""

    def __init__(self, shell: Shell, path: Path, repo_url: str, branch: str = "main") -> None:
        self.shell = shell
        self.path = path
        self.url = repo_url
        self.branch = branch

    def _git(self, *args: str, timeout: float = 300) -> str:
        result = self.shell.run(["git", "--git-dir", str(self.path), *args], timeout=timeout)
        if not result.ok:
            raise BuildFailed(f"git {args[0]} failed: {result.stderr.strip()[:300]}")
        return result.stdout

    def fetch(self) -> None:
        if not (self.path / "HEAD").is_file():
            result = self.shell.run(
                [
                    "git",
                    "clone",
                    "--bare",
                    "--quiet",
                    "--single-branch",
                    "--branch",
                    self.branch,
                    self.url,
                    str(self.path),
                ],
                timeout=1800,
            )
            if not result.ok:
                raise BuildFailed(f"git clone failed: {result.stderr.strip()[:300]}")
        self._git(
            "fetch",
            "--quiet",
            "--prune",
            self.url,
            f"+refs/heads/{self.branch}:refs/heads/{self.branch}",
        )

    def has(self, sha: str) -> bool:
        result = self.shell.run(
            ["git", "--git-dir", str(self.path), "cat-file", "-e", f"{sha}^{{commit}}"], timeout=60
        )
        return result.ok

    def details(self, sha: str) -> CommitDetails:
        out = self._git("log", "-1", "--format=%s%x00%cI", sha).strip()
        title, _, when = out.partition("\x00")
        match = _PR.search(title)
        committed = None
        if when:
            try:
                committed = datetime.fromisoformat(when)
            except ValueError:
                committed = None
        return CommitDetails(
            sha=sha,
            title=_PR.sub("", title).strip() or title,
            pr=int(match.group(1)) if match else None,
            committed_at=committed,
        )

    def is_ancestor(self, older: str, newer: str) -> bool | None:
        """Whether ``older`` is an ancestor of ``newer`` (or the same);
        ``None`` when either is not in the mirror."""
        if not (self.has(older) and self.has(newer)):
            return None
        result = self.shell.run(
            ["git", "--git-dir", str(self.path), "merge-base", "--is-ancestor", older, newer],
            timeout=60,
        )
        return result.code == 0

    def changed_paths(self, old: str, new: str) -> list[str] | None:
        """Paths changed between two commits, ``None`` when ``old`` is not a
        commit of the mirror (the dev checkout)."""
        if not self.has(old):
            return None
        out = self._git("diff", "--name-only", old, new)
        return [line.strip() for line in out.splitlines() if line.strip()]

    def list_files(self, sha: str, folder: str) -> list[str]:
        """File paths under ``folder`` at ``sha`` (for an image release,
        which has no folder to look into)."""
        out = self._git("ls-tree", "--name-only", f"{sha}:{folder.rstrip('/')}")
        return [f"{folder.rstrip('/')}/{line.strip()}" for line in out.splitlines() if line.strip()]

    def between(self, old: str | None, new: str, limit: int = 20) -> list[str]:
        """Commits of ``main`` after ``old`` up to ``new``, newest first."""
        spec = [f"{old}..{new}"] if old and self.has(old) else [new]
        out = self._git("rev-list", "--first-parent", f"--max-count={limit}", *spec)
        return [line.strip() for line in out.splitlines() if line.strip()]

    def archive(self, sha: str, dest: Path) -> None:
        """The commit's files into ``dest`` (plain files, no ``.git``)."""
        dest.mkdir(parents=True, exist_ok=True)
        zip_path = dest.parent / f".{sha}.zip"
        try:
            self._git("archive", "--format=zip", "-o", str(zip_path), sha, timeout=600)
            with zipfile.ZipFile(zip_path) as archive:
                for member in archive.infolist():
                    target = (dest / member.filename).resolve()
                    if dest.resolve() not in target.parents and target != dest.resolve():
                        raise BuildFailed(f"archive member escapes the release: {member.filename}")
                archive.extractall(dest)
        finally:
            zip_path.unlink(missing_ok=True)


def migrations_in(source: Path) -> Migrations:
    """The migration files a release carries, as stems."""

    def stems(folder: Path) -> list[str]:
        if not folder.is_dir():
            return []
        return sorted(p.stem for p in folder.iterdir() if p.suffix in (".sql", ".py"))

    return Migrations(state=stems(source / STATE_MIGRATIONS), lake=stems(source / LAKE_MIGRATIONS))


class ReleaseBuilder:
    def __init__(
        self,
        *,
        home: Path,
        mirror: Mirror,
        shell: Shell,
        clock: Clock,
        heavy_lock_path: Path,
        heavy_lock_stale_minutes: int = 45,
        uv: str = "uv",
        npm: str | None = None,
    ) -> None:
        self.root = home / RELEASES_DIR
        self.mirror = mirror
        self.shell = shell
        self.clock = clock
        self.lock_path = heavy_lock_path
        self.lock_stale = heavy_lock_stale_minutes
        self.uv = uv
        self.npm = npm or shutil.which("npm") or "npm"

    def path_for(self, sha: str) -> Path:
        return self.root / sha

    def built(self, sha: str) -> ReleaseInfo | None:
        info = read_model(self.path_for(sha) / RELEASE_INFO_FILE, ReleaseInfo)
        return info if info is not None and info.sha == sha else None

    def build(self, sha: str) -> ReleaseInfo:
        """Build ``sha`` (or reuse a finished build). Raises
        :class:`BuildFailed`; a failed folder is removed."""
        done = self.built(sha)
        if done is not None:
            return done
        dest = self.path_for(sha)
        self.root.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            remove_tree(dest, self.root)
        try:
            details = self.mirror.details(sha)
            self.mirror.archive(sha, dest)
            env = _clean_env()
            synced = self.shell.run(
                [self.uv, "sync", "--frozen", "--no-dev"],
                cwd=dest,
                env=env,
                timeout=1800,
                low_priority=True,
            )
            if not synced.ok:
                raise BuildFailed(f"uv sync failed: {_tail(synced.stderr)}")
            console = self._console(dest, env)
            info = ReleaseInfo(
                sha=sha,
                pr=details.pr,
                title=details.title,
                built_at=self.clock.now(),
                migrations=migrations_in(dest),
                console_built=console,
            )
            write_json(dest / RELEASE_INFO_FILE, info)
            return info
        except BaseException:
            try:
                if dest.exists():
                    remove_tree(dest, self.root)
            except (OSError, UnsafeDelete):
                pass
            raise

    def _console(self, dest: Path, env: dict[str, str]) -> bool:
        web = dest / "web"
        if not (web / "package.json").is_file():
            return False
        with heavy_lock(self.lock_path, self.clock, stale_minutes=self.lock_stale):
            for args in ([self.npm, "ci", "--no-audit", "--no-fund"], [self.npm, "run", "build"]):
                result = self.shell.run(args, cwd=web, env=env, timeout=1800, low_priority=True)
                if not result.ok:
                    raise BuildFailed(f"{' '.join(args[1:3])} failed: {_tail(result.stderr)}")
        # node_modules is only needed to build; it is large.
        modules = web / "node_modules"
        if modules.is_dir():
            with contextlib.suppress(OSError, UnsafeDelete):
                remove_tree(modules, self.root)
        return (web / "dist").is_dir()

    def pointer(self, info: ReleaseInfo) -> ReleasePointer:
        return ReleasePointer(
            sha=info.sha,
            path=str(self.path_for(info.sha)),
            migrations=info.migrations,
            pr=info.pr,
            title=info.title,
        )

    def prune(self, keep: set[str], keep_count: int) -> list[str]:
        """Delete old release folders: the newest ``keep_count`` and every
        sha in ``keep`` stay. A folder that cannot be deleted now (an exe
        still runs from it) is skipped and tried at the next prune."""
        if not self.root.is_dir():
            return []
        folders = [p for p in self.root.iterdir() if p.is_dir()]

        def built_at(folder: Path) -> float:
            info = read_model(folder / RELEASE_INFO_FILE, ReleaseInfo)
            return info.built_at.timestamp() if info else folder.stat().st_mtime

        folders.sort(key=built_at, reverse=True)
        kept = 0
        removed: list[str] = []
        for folder in folders:
            if folder.name in keep:
                continue
            if kept < keep_count and self.built(folder.name) is not None:
                kept += 1
                continue
            try:
                remove_tree(folder, self.root)
                removed.append(folder.name)
            except (OSError, UnsafeDelete):
                continue
        return removed


def _clean_env() -> dict[str, str]:
    """The build environment: this process's, without a virtualenv that
    would make ``uv`` build into the deployer's own environment."""
    import os

    env = dict(os.environ)
    for name in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)
    return env


def _tail(text: str, size: int = 300) -> str:
    text = text.strip()
    return text[-size:] if len(text) > size else text
