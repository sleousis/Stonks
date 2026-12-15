"""REQ-LAB-RUN-9: a survival test that raises is reported as a failed test
with an error note, and the other tests still run and report."""

from __future__ import annotations

from stonks.core.cancel import Cancelled
from stonks.core.protocols import SurvivalReport
from stonks.lab.survival.base import SurvivalSuite


class _Ok:
    id = "ok"

    def run(self, strategy, context):
        return SurvivalReport(test_id=self.id, passed=True, metrics={"x": 1.0})


class _Raises:
    id = "broken"

    def run(self, strategy, context):
        raise ZeroDivisionError("division by zero")


class _Stops:
    id = "stops"

    def run(self, strategy, context):
        raise Cancelled()


def test_a_raising_test_fails_with_an_error_note_and_the_others_still_report():
    reports = SurvivalSuite([_Raises(), _Ok()]).run(object(), None)
    assert [r.test_id for r in reports] == ["broken", "ok"]
    broken, ok = reports
    assert broken.passed is False
    assert broken.notes.startswith("error:")
    assert "ZeroDivisionError" in broken.notes
    assert broken.metrics == {}
    assert ok.passed is True and ok.metrics == {"x": 1.0}


def test_a_cancel_still_stops_the_suite():
    try:
        SurvivalSuite([_Stops(), _Ok()]).run(object(), None)
    except Cancelled:
        return
    raise AssertionError("a cancel must not become a failed test")
