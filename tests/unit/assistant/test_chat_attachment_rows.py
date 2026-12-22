"""Attachment rows of the agentic chat: storage, metadata, model copies and
the stand-in for models without vision (CHAT-ATT-6, 7, 8, 10, 15, 16).
No network."""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from stonks.assistant.attachments import AttachmentError, AttachmentStore
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.settings import AttachmentSettings
from tests.unit.assistant.chat_support import OWNER, make_state

GPS_IFD = 0x8825


def _store(tmp_path: Path, **settings: Any) -> AttachmentStore:
    s = AttachmentSettings(dir=tmp_path / "att", min_free_disk_mb=0, **settings)
    return AttachmentStore(ChatStore(make_state(tmp_path)), s, tmp_path, ocr=None)


def _photo_with_gps(w: int = 64, h: int = 48) -> bytes:
    img = Image.new("RGB", (w, h), (200, 80, 10))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x0110] = "PhoneModel"  # Model
    exif[GPS_IFD] = {1: "N", 2: (52.0, 31.0, 12.0), 3: "E", 4: (13.0, 24.0, 18.0)}
    out = io.BytesIO()
    img.save(out, format="JPEG", exif=exif.tobytes())
    return out.getvalue()


def _png(w: int, h: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), (10, 120, 200)).save(out, format="PNG")
    return out.getvalue()


def _no_metadata(path: Path) -> None:
    raw = path.read_bytes()
    assert b"Exif" not in raw and b"PhoneMaker" not in raw
    with Image.open(path) as img:
        assert not img.getexif()
        assert "exif" not in img.info


# ---- CHAT-ATT-8: EXIF and GPS removed before storing or sending -------------------------


def test_exif_and_gps_are_removed_from_every_stored_copy(tmp_path):
    data = _photo_with_gps()
    with Image.open(io.BytesIO(data)) as before:  # the fixture really carries GPS
        assert before.getexif().get_ifd(GPS_IFD)
    store = _store(tmp_path)
    att = store.add(OWNER, None, "holiday.jpg", "image/jpeg", data)
    assert att.model_rel_path and att.thumb_rel_path
    for rel in (att.rel_path, att.model_rel_path, att.thumb_rel_path):
        _no_metadata(store.path(rel))


def test_the_model_gets_the_clean_copy(tmp_path):
    store = _store(tmp_path)
    att = store.add(OWNER, None, "holiday.jpg", "image/jpeg", _photo_with_gps())
    _, images = store.for_model(OWNER, [att.id], vision=True)
    assert len(images) == 1
    assert b"Exif" not in images[0] and b"PhoneMaker" not in images[0]


def test_video_frames_lose_their_metadata_too(tmp_path):
    store = _store(tmp_path)
    att = store.add_video(OWNER, None, [_photo_with_gps()], {"durationSeconds": 3})
    (frame,) = store.frames(att)
    assert b"Exif" not in frame and b"PhoneMaker" not in frame


# ---- CHAT-ATT-6: allowlist by magic bytes, images decoded and re-encoded ----------------


def test_the_bytes_decide_the_type_not_the_name(tmp_path):
    store = _store(tmp_path)
    att = store.add(OWNER, None, "notes.txt", "text/plain", _png(40, 30))
    assert att.kind == "image" and att.mime == "image/jpeg"
    with pytest.raises(AttachmentError) as err:
        store.add(OWNER, None, "tool.png", "image/png", b"MZ\x90\x00not an image")
    assert err.value.status == 422
    with pytest.raises(AttachmentError) as err:
        store.add(OWNER, None, "tool.exe", "application/octet-stream", b"MZ\x90\x00\x00")
    assert err.value.status == 415


def test_an_image_is_stored_re_encoded_not_as_uploaded(tmp_path):
    store = _store(tmp_path)
    data = _png(40, 30)
    att = store.add(OWNER, None, "a.png", "image/png", data)
    stored = store.path(att.rel_path).read_bytes()
    assert stored != data and stored[:3] == b"\xff\xd8\xff"


def test_an_image_over_the_pixel_cap_is_refused(tmp_path):
    store = _store(tmp_path, max_pixels=1_000_000, max_image_side=4096)
    with pytest.raises(AttachmentError, match="too many pixels"):
        store.add(OWNER, None, "wide.png", "image/png", _png(1100, 1000))


# ---- CHAT-ATT-7: stored outside served paths under random names -------------------------


def test_files_are_stored_under_random_names_in_the_owners_folder(tmp_path):
    store = _store(tmp_path)
    a = store.add(OWNER, None, "My Secret Plan.txt", "text/plain", b"one")
    b = store.add(OWNER, None, "My Secret Plan.txt", "text/plain", b"two")
    assert a.id != b.id
    for att in (a, b):
        path = store.path(att.rel_path)
        assert "Secret" not in path.name and path.name.startswith(att.id)
        assert path.parent == (tmp_path / "att" / OWNER).resolve()


def test_the_default_folder_is_outside_the_served_console():
    folder = AttachmentSettings().dir
    assert folder.parts[:2] == ("data", "assistant")
    assert "web" not in folder.parts and "dist" not in folder.parts


def test_a_path_outside_the_folder_is_never_read(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(AttachmentError) as err:
        store.path("../state.sqlite")
    assert err.value.status == 404


# ---- CHAT-ATT-10: a text stand-in for models without vision -----------------------------


def test_without_vision_an_image_becomes_its_name_and_size(tmp_path):
    store = _store(tmp_path)
    att = store.add(OWNER, None, "chart.png", "image/png", _png(64, 48))
    parts, images = store.for_model(OWNER, [att.id], vision=False)
    assert images == ()
    (line,) = parts
    assert '"chart.png"' in line and "cannot see images" in line
    assert "KB" in line or " B" in line  # the size is sent


def test_the_size_named_is_the_uploaded_files_size(tmp_path):
    store = _store(tmp_path)
    data = _png(300, 200)
    att = store.add(OWNER, None, "chart.png", "image/png", data)
    (line,), _ = store.for_model(OWNER, [att.id], vision=False)
    assert f"({len(data) / 1024:.0f} KB)" in line or f"({len(data)} B)" in line


def test_without_vision_a_video_becomes_its_length_and_size(tmp_path):
    store = _store(tmp_path)
    att = store.add_video(OWNER, None, [_png(64, 48)], {"name": "clip.mp4", "durationSeconds": 12})
    parts, images = store.for_model(OWNER, [att.id], vision=False)
    assert images == ()
    (line,) = parts
    assert '"clip.mp4"' in line and "12 s" in line and "video frames" in line


# ---- CHAT-ATT-5: the server enforces the video length the browser reports -------------


def test_the_browsers_video_length_is_read_and_enforced(tmp_path):
    """The console sends ``durationS`` (VideoMeta); the server checks it."""
    store = _store(tmp_path)
    with pytest.raises(AttachmentError, match="60 s"):
        store.add_video(OWNER, None, [_png(32, 24)], {"name": "long.mp4", "durationS": 90})
    att = store.add_video(OWNER, None, [_png(32, 24)], {"name": "ok.mp4", "durationS": 12.4})
    assert att.meta["durationSeconds"] == 12.4


# ---- CHAT-ATT-15: downscaled for the model, at most 8 frames ----------------------------


def test_the_model_copy_is_downscaled(tmp_path):
    store = _store(tmp_path, model_image_side=512)
    att = store.add(OWNER, None, "big.png", "image/png", _png(2000, 1000))
    assert (att.width, att.height) == (2000, 1000)
    _, (model_copy,) = store.for_model(OWNER, [att.id], vision=True)
    with Image.open(io.BytesIO(model_copy)) as img:
        assert max(img.size) == 512


def test_a_video_sends_at_most_eight_downscaled_frames(tmp_path):
    store = _store(tmp_path, model_image_side=256)
    assert AttachmentSettings().max_frames == 8
    with pytest.raises(AttachmentError):
        store.add_video(OWNER, None, [_png(32, 24)] * 9, {"durationSeconds": 9})
    att = store.add_video(OWNER, None, [_png(1280, 720)] * 8, {"durationSeconds": 8})
    _, images = store.for_model(OWNER, [att.id], vision=True)
    assert len(images) == 8
    for frame in images:
        with Image.open(io.BytesIO(frame)) as img:
            assert max(img.size) == 256


# ---- CHAT-ATT-16: low disk refuses uploads with a plain message -------------------------


def test_low_disk_refuses_uploads_with_a_plain_message(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.settings = store.settings.model_copy(update={"min_free_disk_mb": 100})
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        "stonks.assistant.attachments.shutil.disk_usage",
        lambda _p: usage._replace(free=10 * 1024 * 1024),
    )
    for upload in (
        lambda: store.add(OWNER, None, "a.txt", "text/plain", b"hi"),
        lambda: store.add_video(OWNER, None, [_png(32, 24)], {"durationSeconds": 1}),
    ):
        with pytest.raises(AttachmentError) as err:
            upload()
        assert err.value.code == "disk_low" and err.value.status == 507
        assert "uploads are paused" in str(err.value)
    assert not (tmp_path / "att" / OWNER).exists()  # nothing half written
