"""Streaming encryption of large files: the off-machine backup archives
(REQ-OPS-BAK-13). Wraps ``cryptography``'s AES-GCM like
:mod:`stonks.security.crypto`; no ``cryptography`` type leaves this module.

A backup can be tens of gigabytes, so it is sealed in chunks and never held
in memory. Envelope encryption: each file gets a fresh 256-bit data key,
wrapped with the active backup key from ``STONKS_BACKUP_KEYS`` (same
``<id>:<base64 key>`` ring format as ``STONKS_SECRET_KEYS``, so a new key
seals while old ones still open).

File layout::

    magic "SOBK1\\n" | key id length (1 byte) | key id
    | wrap nonce (12) | wrapped data key (48) | nonce prefix (7)
    | chunk 0 | chunk 1 | ... | final chunk

Each chunk is at most ``chunk_size`` plaintext bytes sealed with the data
key. Its nonce is the prefix, the chunk number (4 bytes) and a final flag
(1 byte), and the header is the associated data. So a chunk that is
changed, moved, dropped or cut off at the end fails to open, and so does
a file that stops at a chunk boundary.

The backup key never goes into the bucket. Keep it in a password manager:
without it the off-machine copies cannot be opened.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from types import TracebackType
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from stonks.security.crypto import KeyRing, SecretBoxError

BACKUP_KEYS_ENV = "STONKS_BACKUP_KEYS"

MAGIC = b"SOBK1\n"
CHUNK_SIZE = 4 << 20
_TAG = 16
_NONCE = 12
_PREFIX = 7
_WRAPPED = 32 + _TAG


class FileCryptoError(ValueError):
    """A file could not be sealed or opened. Messages never hold key
    material or plaintext."""


def backup_keyring_from_env(environ: Mapping[str, str] | None = None) -> KeyRing:
    """The backup key ring from ``STONKS_BACKUP_KEYS``."""
    env = os.environ if environ is None else environ
    spec = (env.get(BACKUP_KEYS_ENV) or "").strip()
    if not spec:
        raise FileCryptoError(
            f"no backup key: set {BACKUP_KEYS_ENV}='<id>:<base64 key>' "
            "(create one with `stonks backup offsite keygen`) and keep a copy "
            "in your password manager"
        )
    try:
        return KeyRing.parse(spec)
    except SecretBoxError as exc:
        raise FileCryptoError(f"{BACKUP_KEYS_ENV} is invalid: {exc}") from None


def _wrap_aad(key_id: str) -> bytes:
    return b"stonks-backup:" + key_id.encode()


def _nonce(prefix: bytes, index: int, final: bool) -> bytes:
    if index >= 1 << 32:
        raise FileCryptoError("file too large to seal")
    return prefix + index.to_bytes(4, "big") + (b"\x01" if final else b"\x00")


class EncryptingWriter:
    """A write-only file object that seals what is written into ``sink``.
    :meth:`close` writes the final chunk; a writer not closed leaves a file
    that will not open."""

    def __init__(self, sink: BinaryIO, keyring: KeyRing, *, chunk_size: int = CHUNK_SIZE) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        self._sink = sink
        self._chunk = chunk_size
        key_id = keyring.active_key_id
        dek = AESGCM.generate_key(bit_length=256)
        wrap_nonce = os.urandom(_NONCE)
        wrapped = AESGCM(keyring.key(key_id)).encrypt(wrap_nonce, dek, _wrap_aad(key_id))
        self._prefix = os.urandom(_PREFIX)
        id_bytes = key_id.encode()
        self._header = (
            MAGIC + bytes([len(id_bytes)]) + id_bytes + wrap_nonce + wrapped + self._prefix
        )
        self._aead = AESGCM(dek)
        self._buffer = bytearray()
        self._index = 0
        self._closed = False
        sink.write(self._header)

    def write(self, data: bytes | bytearray | memoryview) -> int:
        if self._closed:
            raise ValueError("write to a closed EncryptingWriter")
        self._buffer += data
        # Keep at least one byte back: the last chunk is sealed as final.
        while len(self._buffer) > self._chunk:
            self._emit(bytes(self._buffer[: self._chunk]), final=False)
            del self._buffer[: self._chunk]
        return len(data)

    def _emit(self, plain: bytes, *, final: bool) -> None:
        nonce = _nonce(self._prefix, self._index, final)
        self._sink.write(self._aead.encrypt(nonce, plain, self._header))
        self._index += 1

    def flush(self) -> None:
        self._sink.flush()

    def close(self) -> None:
        if self._closed:
            return
        self._emit(bytes(self._buffer), final=True)
        self._buffer.clear()
        self._closed = True
        self._sink.flush()

    @property
    def closed(self) -> bool:
        return self._closed

    def writable(self) -> bool:
        return True

    def __enter__(self) -> EncryptingWriter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if exc_type is None:
            self.close()


class DecryptingReader:
    """A read-only file object over a sealed ``source``. Every chunk is
    checked before its bytes are returned; a bad or cut-off file raises
    :class:`FileCryptoError`."""

    def __init__(self, source: BinaryIO, keyring: KeyRing, *, chunk_size: int = CHUNK_SIZE) -> None:
        self._source = source
        self._block = chunk_size + _TAG
        magic = source.read(len(MAGIC))
        if magic != MAGIC:
            raise FileCryptoError("not an encrypted Stonks backup")
        id_len = source.read(1)
        if len(id_len) != 1:
            raise FileCryptoError("not an encrypted Stonks backup")
        id_bytes = source.read(id_len[0])
        rest = source.read(_NONCE + _WRAPPED + _PREFIX)
        if len(id_bytes) != id_len[0] or len(rest) != _NONCE + _WRAPPED + _PREFIX:
            raise FileCryptoError("encrypted backup header is cut off")
        key_id = id_bytes.decode(errors="replace")
        wrap_nonce, wrapped, prefix = (
            rest[:_NONCE],
            rest[_NONCE : _NONCE + _WRAPPED],
            rest[_NONCE + _WRAPPED :],
        )
        if key_id not in keyring.key_ids:
            raise FileCryptoError(
                f"backup sealed with key {key_id[:32]!r}, which is not in {BACKUP_KEYS_ENV}"
            )
        try:
            dek = AESGCM(keyring.key(key_id)).decrypt(wrap_nonce, wrapped, _wrap_aad(key_id))
        except InvalidTag:
            raise FileCryptoError(
                f"cannot open the backup: wrong value for key {key_id[:32]!r}"
            ) from None
        self._header = MAGIC + id_len + id_bytes + rest
        self._prefix = prefix
        self._aead = AESGCM(dek)
        self._index = 0
        self._pending = source.read(self._block)
        self._out = bytearray()
        self._done = False

    def _next_chunk(self) -> None:
        block = self._pending
        if not block:
            raise FileCryptoError("encrypted backup is cut off (no final chunk)")
        self._pending = self._source.read(self._block)
        final = not self._pending
        try:
            plain = self._aead.decrypt(
                _nonce(self._prefix, self._index, final), block, self._header
            )
        except InvalidTag:
            raise FileCryptoError(
                f"encrypted backup is damaged or cut off at chunk {self._index}"
            ) from None
        self._index += 1
        self._out += plain
        self._done = final

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            while not self._done:
                self._next_chunk()
            out = bytes(self._out)
            self._out.clear()
            return out
        while len(self._out) < size and not self._done:
            self._next_chunk()
        out = bytes(self._out[:size])
        del self._out[:size]
        return out

    def readable(self) -> bool:
        return True

    def close(self) -> None:
        self._source.close()
