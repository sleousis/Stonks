"""Retention of the main-branch ``sha-<sha>`` images in GHCR (containers plan, lane F)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tools import ghcr_retention as r

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _sha(n: int) -> str:
    return f"sha-{n:040x}"


def _version(vid: int, tags: list[str], age_days: float) -> dict:
    created = (NOW - timedelta(days=age_days)).isoformat().replace("+00:00", "Z")
    return {"id": vid, "created_at": created, "metadata": {"container": {"tags": tags}}}


def test_keeps_the_newest_sha_images_and_deletes_the_rest():
    versions = [_version(i, [_sha(i)], age_days=40 + i) for i in range(1, 8)]
    doomed = r.plan_deletions(versions, keep=3, min_age_days=30, now=NOW)
    # ids 1..3 are the newest (smallest age); 4..7 go.
    assert sorted(doomed) == [4, 5, 6, 7]


def test_never_deletes_an_image_younger_than_the_minimum_age():
    """Rollback and the 14 day frozen folder need recent digests, however
    many merges landed since."""
    versions = [_version(i, [_sha(i)], age_days=i) for i in range(1, 11)]
    assert r.plan_deletions(versions, keep=2, min_age_days=30, now=NOW) == []


def test_release_tags_and_latest_are_never_deleted():
    versions = [
        _version(1, [_sha(1)], age_days=1),
        _version(2, ["v1.0.0", "1.0.0", "1.0", "latest"], age_days=400),
        _version(3, [_sha(3), "v1.1.0"], age_days=300),
        _version(4, [_sha(4)], age_days=300),
    ]
    assert r.plan_deletions(versions, keep=1, min_age_days=30, now=NOW) == [4]


def test_untagged_versions_are_left_alone():
    """Untagged versions can be the platform children of a multi-arch release
    or an attestation; deleting them would break a tagged image."""
    versions = [_version(1, [], age_days=500), _version(2, [_sha(2)], age_days=1)]
    assert r.plan_deletions(versions, keep=0, min_age_days=0, now=NOW) == [2]


def test_a_short_or_odd_sha_tag_counts_as_a_human_tag():
    versions = [_version(1, ["sha-abc"], age_days=500), _version(2, ["sha-main"], age_days=500)]
    assert r.plan_deletions(versions, keep=0, min_age_days=0, now=NOW) == []


def test_protected_tags_survive():
    versions = [_version(i, [_sha(i)], age_days=100 + i) for i in range(1, 5)]
    doomed = r.plan_deletions(versions, keep=1, min_age_days=0, now=NOW, protect={_sha(3)})
    assert sorted(doomed) == [2, 4]


@pytest.mark.parametrize("keep", [-1])
def test_negative_keep_is_refused(keep):
    with pytest.raises(ValueError):
        r.plan_deletions([], keep=keep, min_age_days=0, now=NOW)


def test_versions_url_by_owner_type():
    assert r.versions_url("user", "someone", "stonks").endswith(
        "/users/someone/packages/container/stonks/versions"
    )
    assert r.versions_url("org", "acme", "my/pkg").endswith(
        "/orgs/acme/packages/container/my%2Fpkg/versions"
    )


def test_main_dry_run_lists_without_deleting(monkeypatch, capsys):
    versions = [_version(i, [_sha(i)], age_days=100 + i) for i in range(1, 4)]
    deleted: list[int] = []
    monkeypatch.setattr(r, "fetch_versions", lambda url, token: versions)
    monkeypatch.setattr(r, "delete_version", lambda url, vid, token: deleted.append(vid))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    code = r.main(
        ["--owner", "o", "--package", "stonks", "--keep", "1", "--min-age-days", "0", "--dry-run"]
    )
    assert code == 0
    assert deleted == []
    out = capsys.readouterr().out
    assert "would delete 2" in out


def test_main_deletes_planned_versions(monkeypatch):
    versions = [_version(i, [_sha(i)], age_days=100 + i) for i in range(1, 4)]
    deleted: list[int] = []
    monkeypatch.setattr(r, "fetch_versions", lambda url, token: versions)
    monkeypatch.setattr(r, "delete_version", lambda url, vid, token: deleted.append(vid))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    assert (
        r.main(["--owner", "o", "--package", "stonks", "--keep", "1", "--min-age-days", "0"]) == 0
    )
    assert sorted(deleted) == [2, 3]


def test_main_without_a_token_fails(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert r.main(["--owner", "o", "--package", "stonks"]) == 2
