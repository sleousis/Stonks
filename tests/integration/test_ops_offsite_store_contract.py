"""What every object store promises (REQ-OPS-BAK-14): a place that is gone is
an error, never an empty list or a new folder on this disk, and every failure
is an :class:`ObjectStoreError`."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

pytest.importorskip("moto")

import boto3
from moto import mock_aws

from stonks.ops.config import OffsiteConfig
from stonks.ops.offsite.store import ObjectStore, ObjectStoreError, open_store, store_names
from stonks.ops.offsite.stores.folder import FolderObjectStore
from stonks.ops.offsite.stores.s3 import ACCESS_KEY_ENV, SECRET_KEY_ENV
from stonks.ops.offsite.stores.sftp import SftpObjectStore
from tests.unit.test_ops_offsite_sftp import FakeSftp


@dataclass
class Place:
    store: ObjectStore
    #: Unplug the disk, unmount the share, delete the bucket.
    lose: Callable[[], object]
    #: The folder the objects lie in on this machine, for the stores that have one.
    folder: Path | None = None


@pytest.fixture(params=["folder", "s3", "sftp"])
def place(request, tmp_path, monkeypatch):
    if request.param == "folder":
        root = tmp_path / "disk" / "stonks"
        yield Place(FolderObjectStore(root), lambda: shutil.rmtree(root), root)
    elif request.param == "sftp":
        disk = tmp_path / "server"
        disk.mkdir()
        root = disk / "backups"
        store = SftpObjectStore(lambda: FakeSftp(disk, []), "/backups")
        yield Place(store, lambda: shutil.rmtree(root), root)
    else:
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        with mock_aws():
            client = boto3.client("s3", region_name="us-east-1")
            client.create_bucket(Bucket="stonks-test-bucket")
            cfg = OffsiteConfig(
                enabled=True, store="s3", bucket="stonks-test-bucket", region="us-east-1"
            )
            store = open_store(cfg, {ACCESS_KEY_ENV: "id", SECRET_KEY_ENV: "secret"})
            yield Place(store, lambda: client.delete_bucket(Bucket="stonks-test-bucket"))


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "a.bin"
    path.write_bytes(b"sealed")
    return path


def test_every_store_is_covered():
    assert set(store_names()) == {"folder", "s3", "sftp"}


def test_a_place_made_ready_takes_and_lists_copies(place, source, tmp_path):
    place.store.setup()
    place.store.setup()  # again: nothing changes
    assert place.store.list("") == []
    place.store.upload("stonks/a", source)
    assert [o.key for o in place.store.list("")] == ["stonks/a"]
    place.store.download("stonks/a", tmp_path / "back")
    assert (tmp_path / "back").read_bytes() == b"sealed"
    place.store.delete("stonks/a")
    place.store.delete("stonks/a")
    assert place.store.list("") == []


def test_a_place_that_is_gone_is_an_error(place, source):
    place.store.setup()
    place.lose()
    with pytest.raises(ObjectStoreError):
        place.store.list("stonks/")
    with pytest.raises(ObjectStoreError):
        place.store.upload("stonks/a", source)
    if place.folder is not None:
        assert not place.folder.exists(), "the copy went to a new folder"


def test_an_empty_mount_point_takes_no_copy(place, source):
    """An unmounted share leaves its empty folder on this disk."""
    if place.folder is None:
        pytest.skip("a bucket has no mount point")
    place.store.setup()
    place.lose()
    place.folder.mkdir()
    with pytest.raises(ObjectStoreError, match="offsite setup"):
        place.store.list("stonks/")
    with pytest.raises(ObjectStoreError, match="offsite setup"):
        place.store.upload("stonks/a", source)
    assert list(place.folder.iterdir()) == []


def test_copies_from_before_the_marker_can_still_be_read(place, tmp_path):
    if place.folder is None:
        pytest.skip("a bucket needs no marker")
    (place.folder / "stonks").mkdir(parents=True)
    (place.folder / "stonks" / "old").write_bytes(b"old")
    assert [o.key for o in place.store.list("stonks/")] == ["stonks/old"]
    place.store.download("stonks/old", tmp_path / "back")
    assert (tmp_path / "back").read_bytes() == b"old"


@pytest.mark.parametrize("call", ["upload", "download", "list", "delete"])
def test_a_folder_on_a_failing_disk_raises_store_errors(tmp_path, source, monkeypatch, call):
    root = tmp_path / "disk"
    store = FolderObjectStore(root)
    store.setup()
    store.upload("stonks/a", source)

    def broken(*_args, **_kwargs):
        raise PermissionError("device not ready")

    monkeypatch.setattr("shutil.copyfile", broken)
    monkeypatch.setattr(Path, "unlink", broken)
    monkeypatch.setattr(Path, "rglob", broken)
    run = {
        "upload": lambda: store.upload("stonks/b", source),
        "download": lambda: store.download("stonks/a", tmp_path / "back"),
        "list": lambda: store.list("stonks/"),
        "delete": lambda: store.delete("stonks/a"),
    }[call]
    with pytest.raises(ObjectStoreError, match="device not ready"):
        run()
