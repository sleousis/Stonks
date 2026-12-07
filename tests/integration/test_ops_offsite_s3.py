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
