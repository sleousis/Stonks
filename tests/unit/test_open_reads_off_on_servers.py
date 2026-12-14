"""Loopback open reads stay off on every server profile (REQ-QUAL-SEC-20).

Only the dev profile (STONKS_PROFILE=dev) turns them on, and no shipped
deploy file or the default config sets it."""

from __future__ import annotations

import tomllib
from pathlib import Path

from stonks.config import ApiConfig

ROOT = Path(__file__).resolve().parents[2]


def test_the_code_default_is_off():
    assert ApiConfig().open_reads_on_loopback is False


def test_the_shipped_config_is_off():
    data = tomllib.loads((ROOT / "config" / "default.toml").read_text(encoding="utf-8"))
    assert data["api"]["open_reads_on_loopback"] is False


def test_no_deploy_file_turns_on_the_dev_profile():
    files = [
        p
        for folder in ("deploy", "infra")
        for p in (ROOT / folder).rglob("*")
        if p.is_file() and p.suffix in {".yml", ".yaml", ".env", ".toml", ".tf", ".sh", ".ps1", ""}
    ]
    files.append(ROOT / "Dockerfile")
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        assert "stonks_profile=dev" not in text.replace(" ", "").replace(":", "="), path
        assert "open_reads_on_loopback=true" not in text.replace(" ", ""), path
