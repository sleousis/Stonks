"""One read of the console versions serves every open console (REQ-LEAD-LIVE-6)."""

from __future__ import annotations

from stonks.app.console_events import SharedVersions


def test_open_consoles_share_one_read():
    reads: list[int] = []

    def read():
        reads.append(1)
        return {"halts": str(len(reads))}

    shared = SharedVersions()
    answers = [shared.get(read, max_age=60) for _ in range(20)]
    assert len(reads) == 1 and all(a == {"halts": "1"} for a in answers)
    # A console that opens asks for the versions of this moment.
    assert shared.get(read, max_age=0) == {"halts": "2"}
    assert shared.get(read, max_age=60) == {"halts": "2"}


def test_a_failed_read_is_tried_again():
    shared = SharedVersions()

    def broken():
        raise RuntimeError("busy")

    for _ in range(2):
        try:
            shared.get(broken, max_age=60)
        except RuntimeError:
            continue
        raise AssertionError("the failure must reach the caller")
    assert shared.get(lambda: {"halts": "1"}, max_age=60) == {"halts": "1"}
