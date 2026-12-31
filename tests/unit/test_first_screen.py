"""Today's first reads over one connection (REQ-API-MOB-1): the closed list
of paths, and one outcome per path whatever a read does."""

from __future__ import annotations

import asyncio

from stonks.app.first_screen import LAST_READS, MAX_BYTES, answers, first_screen_paths


def _collect(fetch, paths, **kw):
    async def run():
        return [a async for a in answers(fetch, paths, **kw)]

    return asyncio.run(run())


def test_the_picked_portfolio_goes_into_the_reads_that_take_one():
    plain = first_screen_paths()
    assert plain[0] == "/api/auth/me"
    assert "/api/portfolio" in plain and "/api/orders?limit=50" in plain
    assert not any("{" in p or "portfolio_id" in p for p in plain)
    # The footer on every page reads the version and the data provider.
    assert "/api/deploys/version" in plain and "/api/sources" in plain
    picked = first_screen_paths("pf_1&x=2")
    assert "/api/portfolio?portfolio_id=pf_1%26x%3D2" in picked
    assert "/api/orders?limit=50&portfolio_id=pf_1%26x%3D2" in picked
    assert len(picked) == len(plain) == len(set(plain))


def test_answers_come_as_they_finish():
    async def fetch(path):
        await asyncio.sleep(0.2 if path == "/slow" else 0)
        return f'"{path}"'

    got = _collect(fetch, ["/slow", "/a", "/b"])
    assert [a.path for a in got] == ["/a", "/b", "/slow"]
    assert all(a.kind == "read" for a in got)


def test_a_read_nobody_waits_for_starts_once_the_others_are_out():
    """The markets part of Today is the biggest answer and sits below the
    first screen, so it may not hold up the figures on it."""
    done: list[str] = []

    async def fetch(path):
        if path == LAST_READS[0]:
            assert sorted(done) == ["/a", "/slow"]
        await asyncio.sleep(0.1 if path == "/slow" else 0)
        done.append(path)
        return "1"

    got = _collect(fetch, [LAST_READS[0], "/slow", "/a"])
    assert [(a.path, a.kind) for a in got] == [
        ("/a", "read"),
        ("/slow", "read"),
        (LAST_READS[0], "read"),
    ]
    assert set(LAST_READS) <= set(first_screen_paths())


def test_a_failed_late_or_refused_read_is_skipped_and_the_rest_arrive():
    async def fetch(path):
        if path == "/broken":
            raise RuntimeError("boom")
        if path == "/late":
            await asyncio.sleep(30)
        return None if path == "/refused" else "{}"

    got = {
        a.path: a
        for a in _collect(fetch, ["/broken", "/late", "/refused", "/ok"], read_seconds=0.05)
    }
    assert {p: a.kind for p, a in got.items()} == {
        "/broken": "skip",
        "/late": "skip",
        "/refused": "skip",
        "/ok": "read",
    }


def test_the_answers_stay_under_the_byte_limit():
    async def fetch(path):
        return "x" * (MAX_BYTES - 10 if path == "/big" else 20)

    got = _collect(fetch, ["/big", "/small"], concurrency=1)
    assert [(a.path, a.kind, a.text) for a in got] == [
        ("/big", "read", "x" * (MAX_BYTES - 10)),
        ("/small", "skip", None),
    ]


def test_reads_never_run_more_than_the_limit_at_once():
    running = peak = 0

    async def fetch(_path):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return "1"

    assert len(_collect(fetch, [f"/{i}" for i in range(9)], concurrency=3)) == 9
    assert peak == 3


def test_leaving_stops_the_reads_that_still_wait():
    started: list[str] = []

    async def fetch(path):
        started.append(path)
        await asyncio.sleep(0 if path == "/0" else 30)
        return "1"

    async def run():
        stream = answers(fetch, [f"/{i}" for i in range(4)], concurrency=1)
        async for _ in stream:
            break
        await stream.aclose()
        await asyncio.sleep(0)

    asyncio.run(asyncio.wait_for(run(), 5))
    assert "/3" not in started
