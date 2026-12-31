"""A remote lab worker keeps a finished job until the server has it."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from stonks.api.limits import BodyLimitMiddleware
from stonks.config import Settings
from stonks.lab.offload import remote_worker
from stonks.lab.offload.api_client import LabWorkerApiError, LabWorkerApiUnavailable
from stonks.lab.offload.remote_worker import RemoteLabWorker
from stonks.logging import get_logger

log = get_logger("test")
DONE = {"status": "succeeded", "result": {"verdict": "pass"}, "research": {}}


class _Api:
    """Answers ``complete`` with each scripted error in turn, then takes it."""

    base_url = "https://stonks.test"

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.sent: list[tuple[str, dict]] = []

    def complete(self, job_id: str, body: dict) -> dict:
        self.sent.append((job_id, body))
        if self.errors:
            raise self.errors.pop(0)
        return {}

    def register(self, worker_id: str, **_: object) -> dict:
        return {"poll_seconds": 0.01}

    def claim(self, worker_id: str) -> None:
        return None


def _refused(status: int) -> LabWorkerApiError:
    return LabWorkerApiError("no", status=status)


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch):
    monkeypatch.setattr(remote_worker, "_COMPLETE_DELAYS", (0.0, 0.01))


def _worker(tmp_path, settings, api) -> RemoteLabWorker:
    return RemoteLabWorker(settings, api, work_dir=tmp_path, worker_id="w1", cpus=1)


def _outcome_file(tmp_path, job_id="j1"):
    return tmp_path / "jobs" / job_id / "outcome.json"


BUSY = [_refused(503), _refused(429), _refused(500), LabWorkerApiUnavailable("down")]


def test_a_server_that_is_starting_or_busy_gets_the_result_later(tmp_path, settings):
    api = _Api(*BUSY, *BUSY)  # longer than the list of waits
    worker = _worker(tmp_path, settings, api)
    worker._complete("j1", DONE, log, SimpleNamespace(lost=False))
    assert len(api.sent) == 9
    assert api.sent[-1] == ("j1", {"worker_id": "w1", **DONE})
    assert not _outcome_file(tmp_path).parent.exists()


def test_a_result_too_large_ends_the_job_with_that_reason(tmp_path, settings):
    api = _Api(_refused(413))
    _worker(tmp_path, settings, api)._complete("j1", DONE, log, SimpleNamespace(lost=False))
    _, last = api.sent[-1]
    assert last["status"] == "failed" and "too large" in last["error"]
    assert not _outcome_file(tmp_path).exists()


def test_a_job_the_server_gave_up_on_is_dropped(tmp_path, settings):
    api = _Api(_refused(409))
    _worker(tmp_path, settings, api)._complete("j1", DONE, log, SimpleNamespace(lost=False))
    assert len(api.sent) == 1
    assert not _outcome_file(tmp_path).exists()

    api = _Api(*BUSY)
    _worker(tmp_path, settings, api)._complete("j1", DONE, log, SimpleNamespace(lost=True))
    assert len(api.sent) == 1
    assert not _outcome_file(tmp_path).exists()


def test_a_stopped_worker_keeps_the_result_and_sends_it_when_it_starts_again(
    tmp_path, settings, monkeypatch
):
    monkeypatch.setattr(remote_worker, "_COMPLETE_DELAYS", (60.0,))
    api = _Api(*BUSY)
    worker = _worker(tmp_path, settings, api)
    giving_up = threading.Timer(0.2, worker.request_stop)
    giving_up.start()
    worker._complete("j1", DONE, log, SimpleNamespace(lost=False))
    assert json.loads(_outcome_file(tmp_path).read_text(encoding="utf-8"))["worker_id"] == "w1"

    api = _Api()
    later = RemoteLabWorker(settings, api, work_dir=tmp_path, worker_id="w2", cpus=1)
    assert later.run_once() is None
    assert api.sent == [("j1", {"worker_id": "w1", **DONE})]  # as the worker that ran it
    assert not _outcome_file(tmp_path).exists()


def test_a_broken_leftover_never_blocks_the_worker(tmp_path, settings):
    path = _outcome_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{half", encoding="utf-8")
    api = _Api()
    worker = _worker(tmp_path, settings, api)
    worker.run_once()
    worker.run_once()
    assert api.sent == [] and not path.exists()


def test_a_finished_job_may_be_as_large_as_an_upload():
    limits = BodyLimitMiddleware(None, limits=lambda: (10, 50))  # type: ignore[arg-type]
    for path, cap in [
        ("/api/lab/worker/jobs/job_1/complete", 50),
        ("/api/lab/worker/jobs/job_1/heartbeat", 10),
        ("/api/lab/worker/claim", 10),
    ]:
        assert limits._limit({"path": path, "headers": []})[0] == cap, path
