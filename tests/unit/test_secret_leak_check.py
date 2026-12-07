"""The container secret check (tools/secret_leak_check.py): its fake set,
its leak finder and its secret files."""

from __future__ import annotations

from pathlib import Path

from stonks.env_secrets import FILE_SECRETS, apply_secret_files
from stonks.security.crypto import KEYS_ENV, SecretBox
from tools.secret_leak_check import (
    MOUNT,
    SECRET_NAMES,
    _tail,
    fake_secrets,
    find_leaks,
    write_secret_files,
)


def test_names_match_the_app() -> None:
    assert set(SECRET_NAMES) == set(FILE_SECRETS)


def test_fake_values_are_fresh_and_distinct() -> None:
    one, two = fake_secrets(), fake_secrets()
    assert set(one) == set(SECRET_NAMES)
    assert len(set(one.values())) == len(one)
    assert not set(one.values()) & set(two.values())


def test_fake_key_ring_is_one_the_app_opens(monkeypatch) -> None:
    ring = fake_secrets()["STONKS_SECRET_KEYS"]
    monkeypatch.setenv(KEYS_ENV, ring)
    box = SecretBox.from_env()
    assert box.open(box.seal(b"x", aad="t"), aad="t") == b"x"


def test_find_leaks_names_where_and_which() -> None:
    values = {"STONKS_API_TOKEN": "leakcheck-aaa", "STONKS_SECRET_KEYS": "k1:bare-key-123"}
    texts = {
        "api: docker inspect": '{"Env": ["STONKS_API_TOKEN_FILE=/run/secrets/x"]}',
        "api: docker logs": "boot ... key bare-key-123 ... token leakcheck-aaa",
    }
    found = find_leaks(texts, values)
    assert ("api: docker logs", "STONKS_SECRET_KEYS") in found
    assert ("api: docker logs", "STONKS_API_TOKEN") in found
    assert all(where != "api: docker inspect" for where, _ in found)


def test_clean_texts_have_no_leaks() -> None:
    values = fake_secrets()
    assert find_leaks({"x": "nothing to see"}, values) == []


def test_secret_files_feed_the_app(tmp_path: Path) -> None:
    values = fake_secrets()
    env = write_secret_files(values, tmp_path / "secrets")
    assert set(env) == {f"{n}_FILE" for n in SECRET_NAMES}
    assert all(v.startswith(MOUNT + "/") for v in env.values())
    # the same files read through the app's loader, mounted at tmp_path
    local = {k: str(tmp_path / "secrets" / Path(v).name) for k, v in env.items()}
    applied = apply_secret_files(local)
    assert {n: local[n] for n in applied} == values


def test_log_tail_masks_values() -> None:
    values = {"EODHD_API_KEY": "leakcheck-zzz"}
    assert "leakcheck-zzz" not in _tail("a\nkey=leakcheck-zzz\n", values)
