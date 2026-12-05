"""AppContext.start logs how long it took, so a slow startup on a big lake
shows in the app log with a number, not only as a gap between lines."""

from __future__ import annotations

from typing import Any

from stonks.app import context as context_mod
from stonks.app.context import AppContext
from stonks.config import Settings


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **kw: Any) -> None:
        self.events.append((event, kw))

    def warning(self, event: str, **kw: Any) -> None:
        self.events.append((event, kw))


def test_start_logs_its_duration(tmp_path, monkeypatch):
    base = Settings()
    settings = base.model_copy(
        update={
            "lake": base.lake.model_copy(update={"path": tmp_path / "lake.duckdb"}),
            "state": base.state.model_copy(update={"path": tmp_path / "state.sqlite"}),
        }
    )
    log = _Recorder()
    monkeypatch.setattr(context_mod, "_log", log)
    ctx = AppContext(settings)
    try:
        ctx.start()
    finally:
        ctx.close()
    started = [kw for event, kw in log.events if event == "app.context.started"]
    assert len(started) == 1
    assert isinstance(started[0]["seconds"], float)
    assert started[0]["seconds"] >= 0
