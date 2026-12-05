"""``[ingest.backfill] run_in_app`` and ``auto_start``: off by default, and
settable from ``.env`` (``STONKS_BACKFILL_IN_APP``, ``STONKS_BACKFILL_AUTO_START``)
like the plan, since the shipped ``config/default.toml`` never turns them on."""

from __future__ import annotations

import pytest

from stonks.config import load_settings
from stonks.ingest.backfill.settings import BackfillSettings


def test_off_by_default():
    cfg = BackfillSettings()
    assert (cfg.run_in_app, cfg.auto_start) == (False, False)


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
def test_the_environment_turns_them_on(tmp_path, monkeypatch, value):
    (tmp_path / "s.toml").write_text("")
    monkeypatch.setenv("STONKS_BACKFILL_IN_APP", value)
    monkeypatch.setenv("STONKS_BACKFILL_AUTO_START", value)
    cfg = load_settings(tmp_path / "s.toml").ingest.backfill
    assert (cfg.run_in_app, cfg.auto_start) == (True, True)


def test_the_environment_turns_them_off(tmp_path, monkeypatch):
    (tmp_path / "s.toml").write_text("[ingest.backfill]\nrun_in_app = true\nauto_start = true\n")
    monkeypatch.setenv("STONKS_BACKFILL_IN_APP", "false")
    monkeypatch.delenv("STONKS_BACKFILL_AUTO_START", raising=False)
    cfg = load_settings(tmp_path / "s.toml").ingest.backfill
    assert (cfg.run_in_app, cfg.auto_start) == (False, True)
