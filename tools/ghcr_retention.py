"""Prune old main-branch images (``sha-<full sha>``) from GHCR.

The Images workflow pushes one ``sha-<sha>`` tag per green push to main. This
tool deletes the old ones and keeps:

- the ``--keep`` newest ``sha-`` images,
- every image younger than ``--min-age-days`` (rollback and the 14 day
  frozen folder need recent digests, however many merges landed since),
- every version that carries any other tag (release tags such as
  ``v1.2.3`` and ``latest``),
- every untagged version (the platform children of a multi-arch release and
  attestations; deleting them would break a tagged image),
- tags named with ``--protect``.

    uv run python -m tools.ghcr_retention --owner OWNER --package stonks --keep 30 --min-age-days 30 [--dry-run]

Needs ``GITHUB_TOKEN`` (or ``GH_TOKEN``) with ``packages: write``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

API = "https://api.github.com"
#: A main-branch image tag: ``sha-`` and the full 40 character commit.
SHA_TAG = re.compile(r"^sha-[0-9a-f]{40}$")


def _tags(version: dict) -> list[str]:
    return list(version.get("metadata", {}).get("container", {}).get("tags") or [])


def _created(version: dict) -> datetime:
    return datetime.fromisoformat(version["created_at"].replace("Z", "+00:00"))


def plan_deletions(
    versions: Iterable[dict],
    *,
    keep: int,
    min_age_days: float,
    now: datetime,
    protect: set[str] | frozenset[str] = frozenset(),
) -> list[int]:
    """The version ids to delete. Only versions whose every tag is a
    ``sha-<sha>`` tag can be deleted; see the module docstring."""
    if keep < 0 or min_age_days < 0:
        raise ValueError("keep and min_age_days must be zero or more")
    candidates = []
    for version in versions:
        tags = _tags(version)
        if not tags or not all(SHA_TAG.match(t) for t in tags):
            continue
        candidates.append(version)
    candidates.sort(key=_created, reverse=True)
    cutoff = now - timedelta(days=min_age_days)
    doomed: list[int] = []
    for version in candidates[keep:]:
        if _created(version) > cutoff:
            continue
        if protect.intersection(_tags(version)):
            continue
        doomed.append(int(version["id"]))
    return doomed


def versions_url(owner_type: str, owner: str, package: str) -> str:
    base = "orgs" if owner_type == "org" else "users"
    name = urllib.parse.quote(package, safe="")
    return f"{API}/{base}/{owner}/packages/container/{name}/versions"


def _request(url: str, token: str, method: str = "GET") -> urllib.request.Request:
    return urllib.request.Request(
        url,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )


def fetch_versions(url: str, token: str) -> list[dict]:  # pragma: no cover - network
    versions: list[dict] = []
    next_url: str | None = f"{url}?per_page=100"
    while next_url:
        with urllib.request.urlopen(_request(next_url, token), timeout=30) as resp:
            versions.extend(json.load(resp))
            links = resp.headers.get("Link") or ""
        match = re.search(r'<([^>]+)>;\s*rel="next"', links)
        next_url = match.group(1) if match else None
    return versions


def delete_version(url: str, version_id: int, token: str) -> None:  # pragma: no cover - network
    with urllib.request.urlopen(_request(f"{url}/{version_id}", token, "DELETE"), timeout=30):
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--owner", required=True)
    parser.add_argument("--owner-type", choices=("user", "org"), default="user")
    parser.add_argument("--package", required=True)
    parser.add_argument("--keep", type=int, default=30)
    parser.add_argument("--min-age-days", type=float, default=30)
    parser.add_argument("--protect", action="append", default=[], help="a tag never to delete")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print("GITHUB_TOKEN (or GH_TOKEN) is not set", file=sys.stderr)
        return 2
    url = versions_url(args.owner_type, args.owner, args.package)
    versions = fetch_versions(url, token)
    doomed = plan_deletions(
        versions,
        keep=args.keep,
        min_age_days=args.min_age_days,
        now=datetime.now(UTC),
        protect=set(args.protect),
    )
    by_id = {int(v["id"]): v for v in versions}
    verb = "would delete" if args.dry_run else "deleting"
    print(f"{len(versions)} versions, {verb} {len(doomed)}")
    for vid in doomed:
        print(f"  {vid} {','.join(_tags(by_id[vid]))} {by_id[vid]['created_at']}")
        if not args.dry_run:
            delete_version(url, vid, token)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
