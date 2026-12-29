"""An async test must not keep its fixtures alive after it ends
(tests/fixtures/closed_loops.py)."""

from __future__ import annotations

import gc
import threading
import weakref

import anyio
from anyio.pytest_plugin import get_runner

from tests.fixtures import closed_loops


class _App:
    """Stands for the app a fixture builds."""


def _run_like_the_plugin() -> tuple[weakref.ref, weakref.ref]:
    """What anyio's plugin does for one async test that uses a thread."""
    testargs = {"app": _App()}

    async def body(app: _App) -> None:
        await anyio.to_thread.run_sync(lambda: None)

    with get_runner("asyncio", {}) as runner:
        loop = weakref.ref(runner.get_loop())  # type: ignore[attr-defined]
        runner.run_test(body, testargs)
    return weakref.ref(testargs["app"]), loop


def _join_workers() -> None:
    """anyio tells its worker threads to stop and does not wait. Until one
    has ended it holds its loop, which on a busy machine takes a moment."""
    for thread in threading.enumerate():
        loop = getattr(thread, "loop", None)
        if thread.name == "AnyIO worker thread" and loop is not None and loop.is_closed():
            thread.join(timeout=10)


def test_an_async_test_leaves_neither_its_fixtures_nor_its_loop():
    app, loop = _run_like_the_plugin()
    _join_workers()
    closed_loops.forget_closed_loops()
    gc.collect()
    assert app() is None
    assert loop() is None


def test_a_loop_that_still_runs_keeps_its_values():
    async def main() -> tuple[object, object]:
        await anyio.to_thread.run_sync(lambda: None)
        before = anyio.to_thread.current_default_thread_limiter()
        closed_loops.forget_closed_loops()
        return before, anyio.to_thread.current_default_thread_limiter()

    before, after = anyio.run(main)
    assert before is after


def test_the_suite_forgets_closed_loops_after_every_test(request):
    hooks = request.config.hook.pytest_runtest_teardown.get_hookimpls()
    assert closed_loops.pytest_runtest_teardown in [h.function for h in hooks]
