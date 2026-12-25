"""Let go of the event loops that finished async tests leave behind.

anyio keeps some values per event loop in a global ``WeakKeyDictionary``.
Its pytest plugin runs a test in a task that ends cancelled, and one of
those values is that task. The task leads back to its own loop, so the weak
key never dies and every async test that used a worker thread leaks its loop.

On Python 3.12 the cancelled task's traceback also reaches the frame that
called the test, with the test's fixtures: whole apps. ``test_mcp_isolation``
grew one pytest worker by about 14 MB a test, until the app's memory guard
rightly held research jobs back and later tests found theirs ``queued``. The
app itself is not affected: its loop lives as long as it does.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from anyio import lowlevel


def forget_closed_loops() -> None:
    """Drop what anyio holds for event loops that are closed."""
    held = lowlevel._run_vars
    for loop in list(held):
        is_closed = getattr(loop, "is_closed", None)
        if is_closed is not None and is_closed():
            held.pop(loop, None)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown() -> Iterator[None]:
    """After every fixture is torn down, so the test's own loop is closed."""
    try:
        return (yield)
    finally:
        forget_closed_loops()
