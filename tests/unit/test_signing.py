"""Lines this server can prove it wrote (REQ-FLOW-HONEST-15)."""

from __future__ import annotations

import base64

from stonks.security.crypto import KEY_FILE_ENV, KEYS_ENV, KeyRing
from stonks.security.signing import LineSigner


def _keys(*ids: str) -> str:
    return ",".join(f"{i}:{base64.b64encode(i.encode() * 16)[:44].decode()}" for i in ids)


def test_a_line_reads_back_and_a_changed_one_does_not():
    signer = LineSigner(KeyRing.parse(_keys("k1")), purpose="a")
    line = signer.sign({"checks": 3, "to": None})
    assert signer.read(line) == {"checks": 3, "to": None}
    text, key, mac = line.split(".")
    other = signer.sign({"checks": 0}).split(".")[0]
    for bad in (f"{other}.{key}.{mac}", f"{text}.k9.{mac}", line[:-2], "x", "a.b.c", "", None, 7):
        assert signer.read(bad) is None
    assert LineSigner(KeyRing.parse(_keys("k1")), purpose="b").read(line) is None


def test_a_line_of_an_older_key_still_counts():
    old = LineSigner(KeyRing.parse(_keys("k1")), purpose="a").sign({"n": 1})
    assert LineSigner(KeyRing.parse(_keys("k2", "k1")), purpose="a").read(old) == {"n": 1}


def test_a_server_without_keys_signs_nothing(monkeypatch):
    monkeypatch.delenv(KEYS_ENV, raising=False)
    monkeypatch.delenv(KEY_FILE_ENV, raising=False)
    assert LineSigner.from_env(purpose="a") is None
