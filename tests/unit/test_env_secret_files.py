"""Secrets from files (``<NAME>_FILE``) and the start-up environment.

Containers mount secrets as files, so no secret value sits in the
container's environment where ``docker inspect`` would show it.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from stonks.config import ENV_ONLY_SECRETS
from stonks.env_secrets import (
    FILE_SECRETS,
    SecretFileError,
    apply_secret_files,
    ensure_tmpdir,
    load_env,
)


def _secret(tmp_path: Path, name: str, text: str) -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_every_env_only_secret_has_a_file_variant() -> None:
    for name in ENV_ONLY_SECRETS:
        assert name in FILE_SECRETS
    for name in ("STONKS_MCP_TOKEN", "STONKS_LAB_WORKER_TOKEN", "STONKS_NOTIFY_WEBHOOK_URL"):
        assert name in FILE_SECRETS


def test_file_value_lands_in_the_plain_name(tmp_path: Path) -> None:
    env = {"EODHD_API_KEY_FILE": _secret(tmp_path, "eodhd", "fake-eodhd-123\r\n")}
    applied = apply_secret_files(env)
    assert applied == ["EODHD_API_KEY"]
    assert env["EODHD_API_KEY"] == "fake-eodhd-123"


def test_unknown_names_are_left_alone(tmp_path: Path) -> None:
    # TWS_PASSWORD_FILE belongs to the IB Gateway image, not to Stonks
    env = {"TWS_PASSWORD_FILE": _secret(tmp_path, "tws", "x")}
    assert apply_secret_files(env) == []
    assert "TWS_PASSWORD" not in env


def test_empty_plain_value_counts_as_unset(tmp_path: Path) -> None:
    env = {
        "STONKS_TELEGRAM_BOT_TOKEN": "",
        "STONKS_TELEGRAM_BOT_TOKEN_FILE": _secret(tmp_path, "tg", "123:abc"),
    }
    apply_secret_files(env)
    assert env["STONKS_TELEGRAM_BOT_TOKEN"] == "123:abc"


def test_both_set_and_different_is_refused_without_the_values(tmp_path: Path) -> None:
    env = {
        "STONKS_SMTP_PASSWORD": "plain-value-1",
        "STONKS_SMTP_PASSWORD_FILE": _secret(tmp_path, "smtp", "file-value-2"),
    }
    with pytest.raises(SecretFileError) as err:
        apply_secret_files(env)
    text = str(err.value)
    assert "STONKS_SMTP_PASSWORD" in text
    assert "plain-value-1" not in text and "file-value-2" not in text


def test_applying_twice_is_harmless(tmp_path: Path) -> None:
    env = {"STONKS_API_TOKEN_FILE": _secret(tmp_path, "tok", "tok-1")}
    apply_secret_files(env)
    assert apply_secret_files(env) == []
    assert env["STONKS_API_TOKEN"] == "tok-1"


def test_missing_file_is_a_clear_error(tmp_path: Path) -> None:
    env = {"STONKS_SECRET_KEYS_FILE": str(tmp_path / "nope")}
    with pytest.raises(SecretFileError, match="STONKS_SECRET_KEYS_FILE"):
        apply_secret_files(env)


def test_empty_file_is_an_error(tmp_path: Path) -> None:
    env = {"ALPACA_API_KEY_FILE": _secret(tmp_path, "alp", "  \n")}
    with pytest.raises(SecretFileError, match="empty"):
        apply_secret_files(env)


def test_ensure_tmpdir_creates_the_folder(tmp_path: Path) -> None:
    target = tmp_path / "data" / "tmp"
    made = ensure_tmpdir({"TMPDIR": str(target)})
    assert made == target
    assert target.is_dir()


def test_ensure_tmpdir_without_tmpdir_does_nothing() -> None:
    assert ensure_tmpdir({}) is None


def test_load_env_applies_files_and_tmpdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.delenv("STONKS_METRICS_TOKEN", raising=False)
    monkeypatch.setenv("STONKS_METRICS_TOKEN_FILE", _secret(tmp_path, "m", "metrics-1"))
    target = tmp_path / "t"
    monkeypatch.setenv("TMPDIR", str(target))
    monkeypatch.setattr(tempfile, "tempdir", None)
    load_env()
    import os

    assert os.environ["STONKS_METRICS_TOKEN"] == "metrics-1"
    assert target.is_dir()
    assert Path(tempfile.gettempdir()) == target
