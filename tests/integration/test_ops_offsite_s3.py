"""The ``s3`` object store against moto's in-process S3 (no network)."""

from __future__ import annotations

import pytest

pytest.importorskip("moto")

import boto3
from moto import mock_aws

from stonks.ops.config import OffsiteConfig
from stonks.ops.offsite.store import ObjectStoreError, open_store
from stonks.ops.offsite.stores.s3 import ACCESS_KEY_ENV, SECRET_KEY_ENV, S3ObjectStore

BUCKET = "stonks-test-bucket"
ENV = {ACCESS_KEY_ENV: "test-key-id", SECRET_KEY_ENV: "test-secret"}


@pytest.fixture
def s3(monkeypatch):
    # moto reads the default region; nothing here may reach a real endpoint
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        yield


def _store() -> S3ObjectStore:
    cfg = OffsiteConfig(enabled=True, store="s3", bucket=BUCKET, region="us-east-1")
    store = open_store(cfg, ENV)
    assert isinstance(store, S3ObjectStore)
    return store


def test_upload_list_download_delete(s3, tmp_path):
    store = _store()
    src = tmp_path / "a.bin"
    src.write_bytes(b"sealed bytes" * 1000)
    store.upload("stonks/a.tar.sbk", src)
    store.upload("other/b.tar.sbk", src)

    [obj] = store.list("stonks/")
    assert obj.key == "stonks/a.tar.sbk" and obj.size == 12000

    dest = tmp_path / "back.bin"
    store.download("stonks/a.tar.sbk", dest)
    assert dest.read_bytes() == src.read_bytes()

    store.delete("stonks/a.tar.sbk")
    assert store.list("stonks/") == []


def test_list_pages_through_a_large_bucket(s3, tmp_path):
    store = _store()
    client = boto3.client("s3", region_name="us-east-1")
    for i in range(1005):
        client.put_object(Bucket=BUCKET, Key=f"stonks/{i:05d}", Body=b"x")
    assert len(store.list("stonks/")) == 1005


def test_missing_object_is_a_store_error_without_secrets(s3, tmp_path):
    with pytest.raises(ObjectStoreError) as info:
        _store().download("stonks/missing", tmp_path / "x")
    assert "test-secret" not in str(info.value)


def test_keys_come_from_the_environment_only():
    cfg = OffsiteConfig(enabled=True, store="s3", bucket=BUCKET)
    with pytest.raises(ObjectStoreError, match=ACCESS_KEY_ENV):
        open_store(cfg, {})


def test_whole_offsite_round_trip_through_s3(s3, tmp_path):
    from stonks.ops.backup import create_backup, verify_backup
    from stonks.ops.offsite.target import OffsiteTarget
    from stonks.security.crypto import KeyRing, generate_key
    from tests.integration.test_ops_backup import _seed

    backup = create_backup(_seed(tmp_path / "data"), tmp_path / "backups")
    ring = KeyRing.parse(f"b1:{generate_key()}")
    target = OffsiteTarget(_store(), prefix="stonks/", keyring=ring, chunk_size=4096)
    ref = target.put(backup)
    assert [r.id for r in target.list()] == [ref.id]
    assert verify_backup(target.fetch(ref.id, tmp_path / "restore")).ok


# ---- REQ-OPS-BAK-15: an immutable off-site copy ---------------------------------------

LOCKED = "stonks-locked-bucket"


@pytest.fixture
def locked_bucket(s3):
    boto3.client("s3", region_name="us-east-1").create_bucket(
        Bucket=LOCKED, ObjectLockEnabledForBucket=True
    )
    return LOCKED


def _locked_store(bucket: str = LOCKED, days: int = 30, mode: str = "compliance"):
    cfg = OffsiteConfig(
        enabled=True, store="s3", bucket=bucket, region="us-east-1", lock_days=days, lock_mode=mode
    )
    return open_store(cfg, ENV)


def test_a_locked_copy_cannot_be_deleted_with_the_apps_key(locked_bucket, tmp_path):
    """REQ-OPS-BAK-15: every upload is locked in compliance mode, so the
    same key that wrote it cannot remove the stored version."""
    from botocore.exceptions import ClientError

    src = tmp_path / "a.bin"
    src.write_bytes(b"sealed" * 100)
    _locked_store().upload("stonks/a.tar.sbk", src)
    client = boto3.client("s3", region_name="us-east-1")
    head = client.head_object(Bucket=LOCKED, Key="stonks/a.tar.sbk")
    assert head["ObjectLockMode"] == "COMPLIANCE"
    [version] = client.list_object_versions(Bucket=LOCKED, Prefix="stonks/")["Versions"]
    with pytest.raises(ClientError):
        client.delete_object(Bucket=LOCKED, Key="stonks/a.tar.sbk", VersionId=version["VersionId"])
    with pytest.raises(ObjectStoreError):
        _locked_store().delete("stonks/a.tar.sbk")
    # still there, whole
    assert [o.key for o in _locked_store().list("stonks/")] == ["stonks/a.tar.sbk"]


def test_a_lock_on_a_bucket_without_object_lock_is_refused(s3, tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"x")
    with pytest.raises(ObjectStoreError, match="Object Lock"):
        _locked_store(bucket=BUCKET).upload("stonks/a.tar.sbk", src)


def test_a_copy_that_could_not_be_locked_is_taken_back(locked_bucket, tmp_path):
    """Left in the bucket it would never be locked: the next push skips a
    copy that is already there, while health says every copy is locked."""
    from botocore.exceptions import ClientError

    src = tmp_path / "a.bin"
    src.write_bytes(b"sealed")
    store = _locked_store()
    real = store._client.put_object_retention

    def refuse(**kwargs):
        raise ClientError({"Error": {"Code": "SlowDown"}}, "PutObjectRetention")

    store._client.put_object_retention = refuse
    with pytest.raises(ObjectStoreError, match="lock failed"):
        store.upload("stonks/a.tar.sbk", src)
    assert store.list("stonks/") == []

    store._client.put_object_retention = real
    store.upload("stonks/a.tar.sbk", src)
    client = boto3.client("s3", region_name="us-east-1")
    assert client.head_object(Bucket=LOCKED, Key="stonks/a.tar.sbk")["ObjectLockMode"]


def test_an_unlocked_copy_that_stays_is_named(locked_bucket, tmp_path):
    from botocore.exceptions import ClientError

    src = tmp_path / "a.bin"
    src.write_bytes(b"sealed")
    store = _locked_store()

    def refuse(**kwargs):
        raise ClientError({"Error": {"Code": "AccessDenied"}}, "PutObjectRetention")

    store._client.put_object_retention = refuse
    store._client.delete_object = refuse
    with pytest.raises(ObjectStoreError, match=r"stonks/a\.tar\.sbk is in the bucket without"):
        store.upload("stonks/a.tar.sbk", src)


def test_an_expired_lock_lets_retention_remove_every_version(locked_bucket, tmp_path):
    """After its window a pruned copy leaves no hidden version behind that
    the bucket would bill for ever."""
    src = tmp_path / "a.bin"
    src.write_bytes(b"x")
    _locked_store(days=0).upload("stonks/a.tar.sbk", src)  # no lock, as after expiry
    _locked_store(days=0).upload("stonks/a.tar.sbk", src)  # a second version
    client = boto3.client("s3", region_name="us-east-1")
    _locked_store().delete("stonks/a.tar.sbk")
    versions = client.list_object_versions(Bucket=LOCKED, Prefix="stonks/")
    assert not versions.get("Versions") and not versions.get("DeleteMarkers")


def test_lock_days_need_a_bucket_store(tmp_path):
    with pytest.raises(ValueError, match="lock_days"):
        OffsiteConfig(enabled=True, store="folder", path=tmp_path, lock_days=30)


def test_retention_keeps_copies_still_under_their_lock(locked_bucket, tmp_path, monkeypatch):
    """A push prunes by the retention rules but leaves a copy inside its
    lock window alone, and still succeeds."""
    from datetime import UTC, datetime, timedelta

    from stonks.config import load_settings
    from stonks.ops.backup import run_configured_backup
    from stonks.ops.config import BackupRetention
    from stonks.ops.offsite.service import push_offsite, read_status
    from stonks.security.crypto import generate_key
    from stonks.security.file_crypto import BACKUP_KEYS_ENV
    from tests.integration.test_ops_backup import _seed

    data = tmp_path / "data"
    _seed(data)
    monkeypatch.setenv("STONKS_DATA_DIR", str(data))
    monkeypatch.chdir(tmp_path)
    settings = load_settings(None)
    cfg = OffsiteConfig(
        enabled=True,
        store="s3",
        bucket=LOCKED,
        region="us-east-1",
        lock_days=30,
        retention=BackupRetention(daily=1, weekly=0, monthly=0),
    )
    settings.backup = settings.backup.model_copy(update={"offsite": cfg})
    env = {**ENV, BACKUP_KEYS_ENV: f"b1:{generate_key()}"}
    t0 = datetime(2026, 12, 6, 5, 0, tzinfo=UTC)
    for day in range(2):
        at = t0 + timedelta(days=day)
        run_configured_backup(settings, now=at, prune=False)
        result = push_offsite(settings, environ=env, now=at)
    assert result.pruned == [] and result.kept_locked == ["stonks-20261206T050000Z"]
    assert read_status(settings).locked_until is not None


@pytest.mark.parametrize("code", ["AccessDenied", "StorageCapExceeded"])
def test_a_refused_upload_is_recorded_as_a_failed_push(s3, tmp_path, monkeypatch, code):
    """boto3 wraps the refusal of a managed upload in an error of its own."""
    from botocore.stub import Stubber

    from stonks.ops.backup import run_configured_backup
    from stonks.ops.offsite.service import (
        OffsiteError,
        offsite_health,
        push_offsite,
        read_status,
    )
    from stonks.ops.offsite.target import OffsiteTarget
    from stonks.security.crypto import KeyRing, generate_key
    from tests.integration.test_ops_offsite import T0, _settings

    settings = _settings(tmp_path, monkeypatch)
    run_configured_backup(settings, now=T0)
    store = _store()
    target = OffsiteTarget(
        store,
        prefix="stonks/",
        keyring=KeyRing.parse(f"b1:{generate_key()}"),
        workdir=tmp_path / "w",
    )
    with Stubber(store._client) as stub:
        stub.add_response("list_objects_v2", {"IsTruncated": False})
        stub.add_client_error("put_object", code, http_status_code=403)
        with pytest.raises(OffsiteError, match=code):
            push_offsite(settings, target=target, now=T0)
    assert code in (read_status(settings).last_error or "")
    assert "last push failed" in offsite_health(settings, now=T0).detail


def test_a_failed_managed_download_is_a_store_error(s3, tmp_path, monkeypatch):
    from boto3.exceptions import RetriesExceededError

    store = _store()

    def gives_up(*_args, **_kwargs):
        raise RetriesExceededError(OSError("reset"))

    monkeypatch.setattr(store._client, "download_file", gives_up)
    with pytest.raises(ObjectStoreError, match="RetriesExceededError"):
        store.download("stonks/a", tmp_path / "x")
