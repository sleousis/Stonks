"""Streaming file encryption for off-machine backups (REQ-OPS-BAK-13)."""

from __future__ import annotations

import io
import os

import pytest

from stonks.security.crypto import KeyRing, generate_key
from stonks.security.file_crypto import (
    BACKUP_KEYS_ENV,
    DecryptingReader,
    EncryptingWriter,
    FileCryptoError,
    backup_keyring_from_env,
)


def _ring(*ids: str) -> KeyRing:
    return KeyRing.parse(",".join(f"{i}:{generate_key()}" for i in ids))


def _seal(ring: KeyRing, data: bytes, *, chunk: int = 64) -> bytes:
    out = io.BytesIO()
    with EncryptingWriter(out, ring, chunk_size=chunk) as writer:
        # uneven writes cross chunk boundaries
        for start in range(0, len(data), 37):
            writer.write(data[start : start + 37])
    return out.getvalue()


def _open(ring: KeyRing, blob: bytes, *, chunk: int = 64) -> bytes:
    reader = DecryptingReader(io.BytesIO(blob), ring, chunk_size=chunk)
    parts = []
    while part := reader.read(50):
        parts.append(part)
    return b"".join(parts)


@pytest.mark.parametrize("size", [0, 1, 63, 64, 65, 128, 1000])
def test_round_trip_any_size(size):
    ring = _ring("k1")
    data = os.urandom(size)
    blob = _seal(ring, data)
    if size >= 16:  # a short random string can turn up in ciphertext by chance
        assert data not in blob
    assert _open(ring, blob) == data


def test_read_all_at_once():
    ring = _ring("k1")
    data = os.urandom(300)
    reader = DecryptingReader(io.BytesIO(_seal(ring, data)), ring, chunk_size=64)
    assert reader.read() == data


def test_old_key_still_opens_after_rotation():
    old = _ring("old")
    blob = _seal(old, b"hello backup")
    spec_old = f"old:{_key_text(old, 'old')}"
    rotated = KeyRing.parse(f"new:{generate_key()},{spec_old}")
    assert _open(rotated, blob) == b"hello backup"


def _key_text(ring: KeyRing, key_id: str) -> str:
    import base64

    return base64.urlsafe_b64encode(ring.key(key_id)).decode()


def test_wrong_key_fails():
    blob = _seal(_ring("k1"), b"secret")
    with pytest.raises(FileCryptoError, match="key"):
        _open(_ring("k1"), blob)


def test_unknown_key_id_names_the_env():
    blob = _seal(_ring("k1"), b"secret")
    with pytest.raises(FileCryptoError, match=BACKUP_KEYS_ENV):
        _open(_ring("other"), blob)


def test_tampered_chunk_fails():
    ring = _ring("k1")
    blob = bytearray(_seal(ring, os.urandom(200)))
    blob[-20] ^= 0x01
    with pytest.raises(FileCryptoError):
        _open(ring, bytes(blob))


def test_truncation_at_a_chunk_boundary_fails():
    ring = _ring("k1")
    data = os.urandom(64 * 3)
    blob = _seal(ring, data)
    # drop the final (empty-tail or last) chunk: header + whole chunks only
    cut = blob[: len(blob) - (64 + 16)]
    with pytest.raises(FileCryptoError):
        _open(ring, cut)


def test_reordered_chunks_fail():
    ring = _ring("k1")
    data = os.urandom(64 * 3)
    blob = _seal(ring, data)
    header = len(blob) - 3 * (64 + 16)  # three full chunks, the last one final
    body = blob[header:]
    c = [body[i : i + 80] for i in range(0, 240, 80)]
    swapped = blob[:header] + c[1] + c[0] + c[2]
    with pytest.raises(FileCryptoError):
        _open(ring, swapped)


def test_not_an_encrypted_file():
    with pytest.raises(FileCryptoError, match="not an encrypted"):
        _open(_ring("k1"), b"plain tar bytes here")


def test_keyring_from_env():
    key = generate_key()
    ring = backup_keyring_from_env({BACKUP_KEYS_ENV: f"b1:{key}"})
    assert ring.active_key_id == "b1"


def test_keyring_from_env_missing_says_how():
    with pytest.raises(FileCryptoError, match=BACKUP_KEYS_ENV):
        backup_keyring_from_env({})


def test_keyring_from_env_bad_value_hides_it():
    with pytest.raises(FileCryptoError) as info:
        backup_keyring_from_env({BACKUP_KEYS_ENV: "b1:not-base64!!"})
    assert "not-base64" not in str(info.value)
