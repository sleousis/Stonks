"""AppContext — how every transport opens the lake, state, registry and data
source from ``Settings``.

Connections are opened per operation (per request, per job) rather than
shared: a DuckDB or sqlite3 connection must stay on the thread that uses it,
and transports run operations on worker threads. While the context is
started it keeps one anchor lake connection open so DuckDB's in-process
database instance stays warm and per-operation connects are cheap.

``settings`` is the TOML base with the admin's console overrides laid on
top (:mod:`stonks.config_overrides`). It is re-read at most every
:data:`OVERRIDES_TTL_SECONDS`, and at once after a change made through this
context, so blocks that read settings per run pick a change up without a
restart.

A lake file that does not open never keeps the app down (REQ-DATA-STORE-14).
The context starts without it, :attr:`AppContext.lake_problem` says which
file and why, every use of the lake raises ``LakeUnavailableError``, and the
file is tried again at most every :data:`LAKE_RETRY_SECONDS`.

A lake that was open can be lost too: after an error it cannot undo (a
checkpoint a full disk cut short) DuckDB refuses every later statement of
this process, on every connection, until the last of them closes. The anchor
would keep that broken database for ever, so the context asks the anchor
after each failed use of the lake, lets it go when it is lost, and opens the
file again as above.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

import duckdb

from stonks.app.errors import ConfigurationError, LakeUnavailableError, ValidationError
from stonks.config import Settings
from stonks.engine.settings import EngineBookSettings
from stonks.ingest.sources.base import DataSource
from stonks.ingest.sources.registry import (
    DEFAULT_SOURCE_ID,
    SOURCE_IDS,
    SourceConfigError,
    build_source,
)
from stonks.logging import get_logger
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.lake_open import OPEN_ERRORS, is_file_problem, open_problem
from stonks.store.state import Durability, SqliteState

_log = get_logger("stonks.app.context")

SourceFactory = Callable[[], DataSource]


@dataclass(frozen=True)
class _SharedState:
    context: AppContext
    thread: int
    state: SqliteState


_shared_state: ContextVar[_SharedState | None] = ContextVar("stonks_shared_state", default=None)

#: Longest time a process keeps using settings before it re-reads the
#: console overrides another process may have written.
OVERRIDES_TTL_SECONDS = 2.0
#: Shortest time between two tries to open a lake that did not open.
LAKE_RETRY_SECONDS = 15.0


def _configure_duckdb(settings: Settings) -> None:
    """Cap DuckDB's memory and threads for every connection this process
    opens (``[lake] duckdb_memory_limit``, ``duckdb_threads``). P49: a bad
    value never stops the app; it falls back to the default with a
    warning."""
    from stonks.store.duck import configure_limits

    memory = settings.lake.duckdb_memory_limit
    threads = settings.lake.duckdb_threads
    try:
        configure_limits(memory_limit=memory, threads=threads)
    except ValueError as exc:
        _log.warning("lake.duckdb_limits_ignored", error=str(exc))
        try:
            configure_limits(threads=threads)
        except ValueError:
            configure_limits()


class AppContext:
    def __init__(self, settings: Settings, *, source_factory: SourceFactory | None = None) -> None:
        self._base = settings
        self._effective: Settings | None = None
        self._read_at = 0.0
        #: The console overrides as last read (kept while a read fails).
        self._override_values: dict[str, object] = {}
        self._override_problems: dict[str, str] = {}
        #: The console's intraday portfolios as last read.
        self._books: list[EngineBookSettings] = []
        self._lock = threading.Lock()
        self._source_factory = source_factory
        self._anchor: DuckDBLake | None = None
        self._lake_lock = threading.Lock()
        self._lake_problem: str | None = None
        self._lake_tried_at = 0.0
        _configure_duckdb(settings)

    # ---- settings ----------------------------------------------------------

    @property
    def settings(self) -> Settings:
        """The effective settings: the base with the console overrides."""
        with self._lock:
            now = time.monotonic()
            if self._effective is None or now - self._read_at >= OVERRIDES_TTL_SECONDS:
                self._effective = self._with_overrides()
                self._read_at = now
            return self._effective

    @settings.setter
    def settings(self, value: Settings) -> None:
        self._base = value
        _configure_duckdb(value)
        self.invalidate_settings()

    @property
    def base_settings(self) -> Settings:
        """The TOML and env settings, without the console overrides."""
        return self._base

    @property
    def override_problems(self) -> dict[str, str]:
        """Stored overrides skipped because they no longer validate."""
        _ = self.settings
        return dict(self._override_problems)

    def invalidate_settings(self) -> None:
        """Re-read the overrides on the next access (after a change)."""
        with self._lock:
            self._effective = None

    def _with_overrides(self) -> Settings:
        from stonks.config_overrides import (
            OverrideStore,
            apply_overrides,
            with_stored_gateways,
        )
        from stonks.engine.stored_books import merge_books

        values: dict[str, object] = {}
        path = Path(self._base.state.path)
        base = self._base
        try:
            if path.exists():  # reading never creates it
                with SqliteState(path) as state:  # one connection: this runs every 2 s
                    values = OverrideStore(state).values()
                    self._read_books(state)
            self._override_values = values
            base = with_stored_gateways(self._base)
        except Exception:  # a locked or broken state file never takes the app down
            _log.warning("app.context.overrides_unreadable", exc_info=True)
            if self._effective is not None:
                return self._effective
            values = self._override_values  # asked anew after a change: the last ones hold
        if not values:
            self._override_problems = {}
            return merge_books(base, self._books)
        effective, problems = apply_overrides(base, values)
        if problems and problems != self._override_problems:
            _log.warning("app.context.overrides_skipped", keys=sorted(problems))
        self._override_problems = problems
        return merge_books(effective, self._books)

    def _read_books(self, state: SqliteState) -> None:
        """The intraday portfolios people set up in the console
        (:mod:`stonks.engine.stored_books`)."""
        from stonks.engine.stored_books import read_stored_books

        try:
            self._books = read_stored_books(state, self._base.streaming.source)
        except Exception:  # keep the last list: a book must not vanish for a busy file
            _log.warning("app.context.books_unreadable", exc_info=True)

    # ---- lifecycle ---------------------------------------------------------

    def start(self, *, need_lake: bool = False) -> None:
        """Apply pending migrations to both stores and pin the lake open. A
        lake file that does not open is noted and tried again later, unless
        ``need_lake`` (the deployer's rehearsal must fail on it). A
        migration that fails on an open lake still raises."""
        if self._anchor is not None:
            return
        started = time.perf_counter()
        with self._lake_lock:
            opened = self._open_anchor(must=need_lake)
        with SqliteState(self.settings.state.path) as state:
            state.migrate()
        _log.info(
            "app.context.started",
            seconds=round(time.perf_counter() - started, 3),
            lake="open" if opened else "unavailable",
        )

    def _open_anchor(self, *, must: bool = False) -> bool:
        """Open, migrate and pin the lake (the caller holds ``_lake_lock``).
        False, with the reason kept, when the file does not open."""
        path = self.settings.lake.path
        self._lake_tried_at = time.monotonic()
        try:
            anchor = DuckDBLake(path)
        except OPEN_ERRORS as exc:
            if must:
                raise
            return self._note_lake_problem(open_problem(path, exc), exc)
        try:
            anchor.migrate()
        except BaseException as exc:
            anchor.close()
            if must or not is_file_problem(exc):
                raise
            return self._note_lake_problem(open_problem(path, exc), exc)
        if self._lake_problem is not None:
            _log.info("app.context.lake_back")
        self._anchor, self._lake_problem = anchor, None
        return True

    def _note_lake_problem(self, problem: str, exc: BaseException) -> bool:
        if problem != self._lake_problem:
            _log.error("app.context.lake_unavailable", problem=problem, error=str(exc))
        self._lake_problem = problem
        return False

    @property
    def lake_problem(self) -> str | None:
        """Why the lake does not open, as last tried (``None``: it does).
        Memory only."""
        return self._lake_problem

    def _let_go_of_a_lost_lake(self) -> bool:
        """Whether DuckDB gave up the database the anchor holds. Then the
        anchor is closed and the problem noted, so the next use of the lake
        opens the file again (at once the first time, then at most every
        :data:`LAKE_RETRY_SECONDS` while a connection still holds it)."""
        # held: another thread opens or lets go of the lake right now
        if not self._lake_lock.acquire(blocking=False):
            return False
        try:
            anchor = self._anchor
            if anchor is None:
                return False
            try:
                anchor.con.execute("SELECT 1").fetchall()
                return False
            except duckdb.Error as exc:
                self._anchor = None
                self._lake_tried_at = float("-inf")
                self._note_lake_problem(open_problem(self.settings.lake.path, exc), exc)
            anchor.close()
            return True
        finally:
            self._lake_lock.release()

    def _need_lake(self) -> None:
        """Try a lake that did not open again, at most every
        :data:`LAKE_RETRY_SECONDS`, and refuse while it still does not."""
        problem = self._lake_problem
        if problem is None:
            return
        # one caller tries, the others are refused at once, never queued
        if not self._lake_lock.acquire(blocking=False):
            raise LakeUnavailableError(problem)
        try:
            if self._lake_problem is None:
                return
            due = time.monotonic() - self._lake_tried_at >= LAKE_RETRY_SECONDS
            if not (due and self._open_anchor()):
                raise LakeUnavailableError(self._lake_problem or problem)
        finally:
            self._lake_lock.release()

    @property
    def started(self) -> bool:
        """Both stores are migrated and the lake is held open."""
        return self._anchor is not None

    def close(self) -> None:
        with self._lake_lock:
            if self._anchor is not None:
                self._anchor.close()
                self._anchor = None

    # ---- per-operation resources -------------------------------------------

    @contextmanager
    def lake(self) -> Iterator[DuckDBLake]:
        lake = self._open_lake()
        try:
            yield lake
        except Exception:
            # before the close: while this connection is open no other thread
            # can have opened the file anew, so the answer is about its database
            self._let_go_of_a_lost_lake()
            raise
        finally:
            lake.close()

    def _open_lake(self) -> DuckDBLake:
        self._need_lake()
        try:
            return DuckDBLake(self.settings.lake.path)
        except duckdb.Error:
            # an earlier use lost the database and kept the error to itself
            if not self._let_go_of_a_lost_lake() and self._lake_problem is None:
                raise
        self._need_lake()
        return DuckDBLake(self.settings.lake.path)

    @contextmanager
    def state(self, *, durability: Durability = "full") -> Iterator[SqliteState]:
        """A state connection. ``durability="normal"`` only for background
        bookkeeping (see :data:`stonks.store.state.Durability`). Inside
        :meth:`one_state` it is the shared one."""
        shared = _shared_state.get()
        if (
            shared is not None
            and shared.context is self
            and shared.thread == threading.get_ident()
            and durability == "full"
        ):
            yield shared.state
            return
        state = SqliteState(self.settings.state.path, durability=durability)
        try:
            yield state
        finally:
            state.close()

    @contextmanager
    def one_state(self) -> Iterator[None]:
        """Every :meth:`state` this thread opens inside the block is one
        connection. Opening one costs milliseconds, and an answer put
        together from many small reads would pay that for each. For reads
        that do not wait on anything: never hold it across an ``await``."""
        with self.state() as state:
            token = _shared_state.set(_SharedState(self, threading.get_ident(), state))
            try:
                yield
            finally:
                _shared_state.reset(token)

    @contextmanager
    def registry(self) -> Iterator[StrategyRegistry]:
        with self.state() as state:
            yield self.registry_on(state)

    def registry_on(self, state: SqliteState) -> StrategyRegistry:
        return StrategyRegistry(state=state, artifacts_dir=self.settings.registry.artifacts_dir)

    def build_source(self, source_id: str | None = None) -> DataSource:
        """The data source ``source_id`` (default: the registry's default)
        built from ``[sources]`` via :func:`stonks.ingest.sources.registry.build_source`.

        Raises ``ValidationError`` for an unknown id and
        ``ConfigurationError`` when it can't be built (e.g. no EODHD key).
        A ``source_factory`` given at construction (tests) wins for every id.
        """
        if self._source_factory is not None:
            return self._source_factory()
        sid = source_id or DEFAULT_SOURCE_ID
        if sid not in SOURCE_IDS:
            raise ValidationError(f"unknown source {sid!r}; choose one of {list(SOURCE_IDS)}")
        try:
            return build_source(sid, self.settings.sources)
        except SourceConfigError as exc:
            raise ConfigurationError(f"{sid} source unavailable: {exc}") from None
