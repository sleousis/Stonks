"""Recordings rotate per day, are pruned after ``retain_days`` and stop
cleanly on a full disk (REQ-ADV-STREAM-18)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from stonks.core.clock import FakeClock
from stonks.core.stream import TradeTick
from stonks.streaming.recorder import StreamRecorder, read_recording
from stonks.streaming.settings import StreamingSettings

T0 = datetime(2026, 9, 28, 23, 59, 50, tzinfo=UTC)


def trade(when: datetime) -> TradeTick:
    return TradeTick("BTC-USD.CC", when, 100.0, 1, "fake")


def test_a_chunk_never_spans_two_days(tmp_path):
    clock = FakeClock(T0)
    rec = StreamRecorder(tmp_path, chunk_events=100, clock=clock)
    for s in (0, 5, 15, 20):  # 23:59:50 .. 00:00:10
        when = T0 + timedelta(seconds=s)
        clock.set(when)
        rec.write(trade(when))
    rec.close()
    assert sorted(p.parent.name for p in rec.files) == ["2026-09-28", "2026-09-29"]
    assert len(list(read_recording(tmp_path))) == 4


def _day(root, name: str) -> None:
    folder = root / name
    folder.mkdir()
    (folder / "part-x.parquet").write_bytes(b"x")


def test_old_day_folders_are_pruned_and_others_are_left_alone(tmp_path):
    for name in ("2026-08-01", "2026-09-01", "2026-09-27"):
        _day(tmp_path, name)
    keep = tmp_path / "notes"
    keep.mkdir()
    (keep / "part-y.parquet").write_bytes(b"y")
    odd = tmp_path / "2026-07-01"
    odd.mkdir()
    (odd / "mine.txt").write_text("not a chunk")
    clock = FakeClock(T0)
    rec = StreamRecorder(tmp_path, clock=clock, retain_days=7)
    rec.write(trade(T0))
    rec.close()
    left = sorted(p.name for p in tmp_path.iterdir())
    assert "2026-08-01" not in left and "2026-09-01" not in left
    assert "2026-09-27" in left and "notes" in left
    # a folder with something that is not a chunk keeps it (and stays)
    assert (odd / "mine.txt").exists()


def test_retain_zero_keeps_everything(tmp_path):
    _day(tmp_path, "2020-01-01")
    rec = StreamRecorder(tmp_path, clock=FakeClock(T0), retain_days=0)
    rec.write(trade(T0))
    rec.close()
    assert (tmp_path / "2020-01-01").exists()


def test_prune_runs_again_on_a_new_day(tmp_path):
    clock = FakeClock(T0)
    rec = StreamRecorder(tmp_path, chunk_events=1, clock=clock, retain_days=1)
    rec.write(trade(T0))  # writes 2026-09-28
    _day(tmp_path, "2026-09-27")
    nxt = T0 + timedelta(days=1, seconds=20)
    clock.set(nxt)
    rec.write(trade(nxt))  # day 2026-09-30: cutoff 2026-09-29
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["2026-09-30"]
    assert rec.prune(date(2026, 9, 30)) == []


def test_a_failed_chunk_stops_recording_and_tells_the_hook(tmp_path):
    reasons: list[str] = []

    class Broken(StreamRecorder):
        def _write_chunk(self, rows, target):  # type: ignore[override]
            raise OSError(28, "No space left on device")

    rec = Broken(tmp_path, chunk_events=1, clock=FakeClock(T0), on_stop=reasons.append)
    rec.write(trade(T0))
    rec.write(trade(T0 + timedelta(seconds=1)))
    assert rec.stopped is not None and "No space left" in rec.stopped
    assert len(reasons) == 1
    assert rec.events_written == 0 and rec.files == []
    assert not list(tmp_path.rglob("*.tmp"))


def test_retention_is_a_setting():
    cfg = StreamingSettings.model_validate({"record": {"retain_days": 3}})
    assert cfg.record.retain_days == 3
    assert StreamingSettings().record.retain_days == 30
