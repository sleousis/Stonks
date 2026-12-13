"""The shared fault harness (REQ-QUAL-TEST-10): break one part of Stonks, and
put it back.

A test asks for the ``faults`` fixture (``tests/faults/conftest.py``, or
import it into another package's conftest) and switches a fault on for the
length of a ``with`` block:

======================  ====================================================
``lake_held(path)``     another real process holds the lake's write lock
``state_held(path)``    another connection holds the state DB's write lock
``slow_state()``        every state query waits until the block ends
``full_disk()``         every lake and state write fails as a full disk does
``vendor(status)``      an EODHD source whose every answer is that HTTP status
``broker_timeout()``    a broker whose every call times out
``hanging()``           a callable that never answers until the block ends
``dead_model()``        the address of a model server nothing listens on
======================  ====================================================

The faults are real where a test can make them so (the locks, the dead
address), and raise what the real library raises where it cannot (a full
disk). Nothing here waits longer than :data:`STALL_LIMIT`.
"""

from __future__ import annotations

import re
import socket
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb
import pytest
import requests

from stonks.execution.brokers.base import BrokerUnavailableError
from stonks.ingest.sources.eodhd import EodhdDataSource
from stonks.store import state as state_mod
from stonks.store.lake import DuckDBLake

#: No stalled thread outlives this, so a broken test ends on its own.
STALL_LIMIT = 30.0
SQLITE_FULL = "database or disk is full"
LAKE_FULL = (
    'IO Error: Could not write file "lake.duckdb.wal": There is not enough space on the disk.'
)

_WRITES = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE|CREATE|ALTER|COPY|COMMIT)\b", re.I)
#: Holds the lake until its standard input closes.
_HOLDER = (
    "import sys, duckdb; con = duckdb.connect(sys.argv[1]);"
    " print('held', flush=True); sys.stdin.read()"
)


class _LakeConnection:
    """A DuckDB connection that asks ``rule`` before each statement."""

    def __init__(self, con: Any, rule: Callable[[str], None]) -> None:
        self._con = con
        self._rule = rule

    def __getattr__(self, name: str) -> Any:
        return getattr(self._con, name)

    def execute(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        self._rule(str(query))
        return self._con.execute(query, *args, **kwargs)

    def append(self, *args: Any, **kwargs: Any) -> Any:
        self._rule("INSERT")
        return self._con.append(*args, **kwargs)

    def cursor(self) -> _LakeConnection:
        return _LakeConnection(self._con.cursor(), self._rule)


def _refuse_lake_write(query: str) -> None:
    if _WRITES.match(query):
        raise duckdb.IOException(LAKE_FULL)


def _refuse_state_write(query: str) -> None:
    if _WRITES.match(query):
        raise sqlite3.OperationalError(SQLITE_FULL)


class _VendorAdapter(requests.adapters.BaseAdapter):
    """Answers every request with one status, off the network."""

    def __init__(self, status: int, calls: list[str]) -> None:
        super().__init__()
        self._status = status
        self._calls = calls

    def send(self, request: Any, *_args: Any, **_kwargs: Any) -> requests.Response:
        self._calls.append(str(request.url).split("?")[0])
        response = requests.Response()
        response.status_code = self._status
        response.url = str(request.url)
        response.request = request
        response._content = f"HTTP {self._status}".encode()
        return response

    def close(self) -> None:
        return None


class DeadBroker:
    """Every call fails as a broker that does not answer does."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*_args: Any, **_kwargs: Any) -> Any:
            raise BrokerUnavailableError("the broker did not answer in time")

        return call


class Faults:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch

    # ---- locks ---------------------------------------------------------------------

    @contextmanager
    def lake_held(self, path: Path) -> Iterator[None]:
        """Another process holds the lake's write lock. No connection of
        this process may be open on it."""
        hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        holder = subprocess.Popen(
            [sys.executable, "-c", _HOLDER, str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            **hidden,
        )
        try:
            assert holder.stdout is not None
            assert holder.stdout.readline().strip() == "held"
            yield
        finally:
            holder.communicate(timeout=STALL_LIMIT)

    @contextmanager
    def state_held(self, path: Path, *, wait_seconds: float = 0.1) -> Iterator[None]:
        """Another connection holds the state DB's write lock. New
        connections wait ``wait_seconds`` for it instead of ten seconds."""
        # a test may end the block from another thread than it began on
        holder = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        holder.execute("BEGIN IMMEDIATE")
        try:
            with self._monkeypatch.context() as patch:
                patch.setattr(state_mod, "BUSY_TIMEOUT_SECONDS", wait_seconds)
                yield
        finally:
            holder.execute("ROLLBACK")
            holder.close()

    # ---- slow and full ---------------------------------------------------------------

    @contextmanager
    def slow_state(self) -> Iterator[threading.Event]:
        """Every query on a state connection opened in the block waits until
        the block ends (or the yielded event is set)."""
        release = threading.Event()

        def wait(_query: str) -> None:
            release.wait(STALL_LIMIT)

        try:
            with self._state_rule(wait):
                yield release
        finally:
            release.set()

    @contextmanager
    def full_disk(self, *, lake: bool = True, state: bool = True) -> Iterator[None]:
        """Every write to a store opened in the block fails as on a full
        disk. Reads still work, as they do on a real one."""
        with self._monkeypatch.context() as patch:
            if lake:
                opened = DuckDBLake.__init__

                def init(db: DuckDBLake, *args: Any, **kwargs: Any) -> None:
                    opened(db, *args, **kwargs)
                    db._con = _LakeConnection(db._con, _refuse_lake_write)  # type: ignore[assignment]

                patch.setattr(DuckDBLake, "__init__", init)
            if state:
                with self._state_rule(_refuse_state_write):
                    yield
            else:
                yield

    @contextmanager
    def _state_rule(self, rule: Callable[[str], None]) -> Iterator[None]:
        connect = sqlite3.connect

        def faulty(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            base = kwargs.pop("factory", sqlite3.Connection)

            class Faulty(base):  # type: ignore[misc,valid-type]
                def execute(self, sql: str, *params: Any) -> sqlite3.Cursor:
                    if not sql.lstrip().upper().startswith("PRAGMA"):
                        rule(sql)
                    return super().execute(sql, *params)

            return connect(*args, factory=Faulty, **kwargs)

        with self._monkeypatch.context() as patch:
            patch.setattr(sqlite3, "connect", faulty)
            yield

    @contextmanager
    def hanging(self) -> Iterator[Callable[..., Any]]:
        """A callable that answers nothing until the block ends, to put in
        place of a slow read."""
        release = threading.Event()

        def hang(*_args: Any, **_kwargs: Any) -> Any:
            release.wait(STALL_LIMIT)
            raise TimeoutError("the stalled read was let go")

        try:
            yield hang
        finally:
            release.set()

    # ---- other people's servers ------------------------------------------------------

    @staticmethod
    def vendor(status: int) -> tuple[EodhdDataSource, list[str]]:
        """An EODHD source whose every answer is ``status`` (401: the key is
        refused, 402: the day's calls are used up), and the URLs it asked."""
        calls: list[str] = []
        session = requests.Session()
        session.mount("https://", _VendorAdapter(status, calls))
        source = EodhdDataSource(
            "not-a-real-key", base_url="https://vendor.test/api", session=session, max_retries=1
        )
        return source, calls

    @staticmethod
    def broker_timeout() -> DeadBroker:
        return DeadBroker()

    @staticmethod
    def dead_model() -> str:
        """A loopback address nothing listens on."""
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        return f"http://127.0.0.1:{port}"
