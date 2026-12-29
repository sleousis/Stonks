"""Live, nested progress for long jobs (docs/design/live-progress.md).

A job's progress is a tree of steps. Code deep inside a job reports through
an ambient API that does nothing when no job is listening::

    with tracking(tracker):                          # the job runner does this
        plan([("data", "Loading data", 2), ("tuning", "Tuning", 45)])
        with step("tuning", "Tuning", total=20, unit="trial") as tuning:
            ...
            tuning.advance()                         # one unit done
        current().detail("AAPL.US")                  # innermost running step

:class:`ProgressTracker` holds the tree behind one lock and does no I/O.
:meth:`ProgressTracker.snapshot` renders the ``JobProgress`` document (the
weighted roll-up, the ETAs, the active path), which the job runner's writer
thread stores. Work in pool worker processes reports through a
:class:`WorkerReporter`, whose coalesced :class:`WorkerMessage` batches the
parent grafts under the task's node with :meth:`StepHandle.apply`.

This module has no dependency outside the standard library and ``core``.
``ContextVar`` values do not cross into ``ThreadPoolExecutor`` threads: code
that hands work to a thread wraps the call in ``contextvars.copy_context().run``.
"""

from __future__ import annotations

import copy
import json
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import suppress
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from stonks.core.clock import SYSTEM_CLOCK, Clock

StepStatus = Literal["pending", "running", "done", "failed", "cancelled", "skipped"]
JobOutcome = Literal["succeeded", "failed", "cancelled"]

STEP_STATUSES: frozenset[str] = frozenset(
    {"pending", "running", "done", "failed", "cancelled", "skipped"}
)
FINISHED: frozenset[str] = frozenset({"done", "failed", "cancelled", "skipped"})
#: Finished children that may be pruned into ``hidden_done`` (failed ones stay).
_PRUNABLE: frozenset[str] = frozenset({"done", "cancelled", "skipped"})

#: Schema version of the ``JobProgress`` document.
DOCUMENT_VERSION = 1
#: The stored document stays under this many bytes (compact JSON).
MAX_DOCUMENT_BYTES = 64 * 1024
#: Deeper steps fold into their depth-6 ancestor's ``detail``.
MAX_DEPTH = 6
#: A parent with more children than this prunes its oldest finished ones.
MAX_CHILDREN = 12
#: Finished children always kept per parent, newest first.
KEEP_FINISHED = 3
#: A step this deep or deeper (root 0, stage 1, trial 2) that finishes
#: ``done`` drops its children: its own line and timing stay, its inner
#: steps (loading, simulating, metrics) would only make the finished tree long.
COLLAPSE_DEPTH = 2
LABEL_MAX = 80
DETAIL_MAX = 120
#: A running step never shows more than this; only finishing makes it 1.
RUNNING_CAP = 0.99

#: Step ETA: shown once this many units are done and the step ran this long.
STEP_ETA_MIN_UNITS = 2
STEP_ETA_MIN_SECONDS = 20.0
#: Overall ETA: shown once the job is this far and ran this long.
ROUGH_ETA_MIN_FRACTION = 0.03
ROUGH_ETA_MIN_SECONDS = 60.0


def _cut(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def plural(unit: str, n: int = 2) -> str:
    """``unit`` in the plural when ``n`` is not 1 ("day" -> "days")."""
    if n == 1 or not unit:
        return unit
    if unit.endswith("y") and len(unit) > 1 and unit[-2] not in "aeiou":
        return unit[:-1] + "ies"
    if unit.endswith(("s", "x", "ch", "sh")):
        return unit + "es"
    return unit + "s"


def counted(n: int, unit: str) -> str:
    """The number with its unit, spelled for the number: "1 order", "3 orders"."""
    return f"{n} {plural(unit, n)}"


def _iso(when: datetime | None) -> str | None:
    return None if when is None else when.isoformat()


# ---- the tree --------------------------------------------------------------


class _Node:
    __slots__ = (
        "children",
        "depth",
        "detail",
        "done",
        "finished_at",
        "hidden_done",
        "hidden_weight",
        "index",
        "key",
        "label",
        "parent",
        "sent",
        "started_at",
        "status",
        "total",
        "unit",
        "updated_at",
        "weight",
    )

    def __init__(self, key: str, label: str, parent: _Node | None, *, weight: float = 1.0) -> None:
        self.key = str(key)
        self.label = _cut(label, LABEL_MAX) or self.key
        self.parent = parent
        self.depth = 0 if parent is None else parent.depth + 1
        self.status: str = "pending"
        self.done = 0
        self.total: int | None = None
        self.unit: str | None = None
        self.weight = float(weight)
        self.detail: str | None = None
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None
        self.updated_at: datetime | None = None
        self.hidden_done = 0
        self.hidden_weight = 0.0
        self.children: list[_Node] = []
        self.index: dict[str, _Node] = {}
        #: A worker reporter already sent this node to the parent.
        self.sent = False

    def add(self, child: _Node) -> _Node:
        self.children.append(child)
        self.index[child.key] = child
        return child

    def remove(self, child: _Node) -> None:
        self.children.remove(child)
        if self.index.get(child.key) is child:
            del self.index[child.key]

    def walk(self) -> Iterator[_Node]:
        yield self
        for child in self.children:
            yield from child.walk()


def _finish_order(node: _Node) -> float:
    when = node.finished_at or node.updated_at
    return when.timestamp() if when is not None else 0.0


def _prune(parent: _Node) -> None:
    """Fold the oldest finished children into ``hidden_done`` while the
    parent holds more than :data:`MAX_CHILDREN`, always keeping running,
    pending and failed children and the last :data:`KEEP_FINISHED` finished."""
    if len(parent.children) <= MAX_CHILDREN:
        return
    finished = [c for c in parent.children if c.status in _PRUNABLE]
    finished.sort(key=_finish_order)
    removable = finished[:-KEEP_FINISHED] if len(finished) > KEEP_FINISHED else []
    for child in removable:
        if len(parent.children) <= MAX_CHILDREN:
            break
        parent.remove(child)
        parent.hidden_done += 1
        parent.hidden_weight += child.weight


# ---- handles ---------------------------------------------------------------


PlanItem = tuple[str, str] | tuple[str, str, float]


class StepHandle:
    """One step of a tracker's tree. Every method is thread safe."""

    active = True

    def __init__(self, tracker: ProgressTracker, node: _Node) -> None:
        self.tracker = tracker
        self.node = node

    @property
    def key(self) -> str:
        return self.node.key

    @property
    def label(self) -> str:
        return self.node.label

    @property
    def status(self) -> str:
        return self.node.status

    @property
    def done(self) -> int:
        return self.node.done

    @property
    def total(self) -> int | None:
        return self.node.total

    def advance(self, n: int = 1) -> None:
        """``n`` more units done."""
        self.tracker.step_advance(self.node, n)

    def update(
        self,
        *,
        done: int | None = None,
        total: int | None = None,
        unit: str | None = None,
        label: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Set any of the step's fields; ``None`` leaves a field as it is."""
        self.tracker.step_update(
            self.node, done=done, total=total, unit=unit, label=label, detail=detail
        )

    def detail(self, text: str | None) -> None:
        """One short line of context ("AAPL.US"); ``None`` clears it."""
        self.tracker.step_detail(self.node, text)

    def plan(self, items: Iterable[PlanItem]) -> None:
        """Declare upcoming children as ``pending``: ``(key, label[, weight])``."""
        self.tracker.step_plan(self.node, items)

    def child(
        self,
        key: str,
        label: str | None = None,
        *,
        total: int | None = None,
        unit: str | None = None,
        weight: float | None = None,
        detail: str | None = None,
    ) -> StepHandle:
        """Start a child step now (no ambient binding); finish it with
        :meth:`finish`. A ``pending`` child of that key is started."""
        return self.tracker.step_open(self.node, key, label, total, unit, weight, detail)

    def child_status(self, key: str, status: StepStatus) -> None:
        """Set the status of the child ``key`` (e.g. skip a planned step)."""
        self.tracker.step_child_status(self.node, key, status)

    def finish(self, status: StepStatus = "done") -> None:
        self.tracker.step_finish(self.node, status)

    def skip(self) -> None:
        self.finish("skipped")

    def fail(self) -> None:
        self.finish("failed")

    def apply(self, messages: WorkerMessage | Sequence[WorkerMessage]) -> None:
        """Graft worker messages under this step's ``task-{i}`` children."""
        self.tracker.apply(messages, at=self)

    def __enter__(self) -> StepHandle:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _FoldedHandle(StepHandle):
    """A step deeper than :data:`MAX_DEPTH`: it writes its state into the
    depth-6 ancestor's ``detail`` instead of adding a node."""

    def __init__(
        self,
        tracker: ProgressTracker,
        anchor: _Node,
        label: str,
        total: int | None,
        unit: str | None,
    ) -> None:
        super().__init__(tracker, anchor)
        self._label = label
        self._done = 0
        self._total = total
        self._unit = unit
        self._show()

    @property
    def key(self) -> str:
        return self._label

    @property
    def label(self) -> str:
        return self._label

    @property
    def done(self) -> int:
        return self._done

    @property
    def total(self) -> int | None:
        return self._total

    def _show(self) -> None:
        text = self._label
        if self._total is not None:
            text += f": {self._done:,} of {self._total:,}"
            if self._unit:
                text += f" {plural(self._unit, self._total)}"
        self.tracker.step_detail(self.node, text)

    def advance(self, n: int = 1) -> None:
        self._done += n
        self._show()

    def update(
        self,
        *,
        done: int | None = None,
        total: int | None = None,
        unit: str | None = None,
        label: str | None = None,
        detail: str | None = None,
    ) -> None:
        if done is not None:
            self._done = done
        if total is not None:
            self._total = total
        if unit is not None:
            self._unit = unit
        if label is not None:
            self._label = label
        self._show()

    def detail(self, text: str | None) -> None:
        return None

    def plan(self, items: Iterable[PlanItem]) -> None:
        return None

    def child(
        self,
        key: str,
        label: str | None = None,
        *,
        total: int | None = None,
        unit: str | None = None,
        weight: float | None = None,
        detail: str | None = None,
    ) -> StepHandle:
        return _FoldedHandle(self.tracker, self.node, label or key, total, unit)

    def child_status(self, key: str, status: StepStatus) -> None:
        return None

    def finish(self, status: StepStatus = "done") -> None:
        return None


class _NoopHandle(StepHandle):
    """What every call returns when no tracker is bound: does nothing."""

    active = False

    def __init__(self) -> None:
        pass

    key = label = ""  # type: ignore[assignment]
    status = "pending"  # type: ignore[assignment]
    done = 0  # type: ignore[assignment]
    total = None  # type: ignore[assignment]

    def advance(self, n: int = 1) -> None:
        return None

    def update(self, **_: Any) -> None:  # type: ignore[override]
        return None

    def detail(self, text: str | None) -> None:
        return None

    def plan(self, items: Iterable[PlanItem]) -> None:
        return None

    def child(self, key: str, label: str | None = None, **_: Any) -> StepHandle:  # type: ignore[override]
        return self

    def child_status(self, key: str, status: StepStatus) -> None:
        return None

    def finish(self, status: StepStatus = "done") -> None:
        return None

    def apply(self, messages: WorkerMessage | Sequence[WorkerMessage]) -> None:
        return None


NOOP: StepHandle = _NoopHandle()

_CURRENT: ContextVar[StepHandle | None] = ContextVar("stonks_progress_step", default=None)


# ---- worker messages -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorkerMessage:
    """The state of one node of a worker's task, sent to the parent process.

    ``path`` is the chain of keys below the task's node (``()`` is the task
    node itself, ``task-{task_index}`` in the parent). ``op`` is the node's
    status. Each message carries the node's whole state, so the parent can
    apply them coalesced and out of order."""

    task_index: int
    path: tuple[str, ...]
    op: StepStatus
    done: int = 0
    total: int | None = None
    label: str | None = None
    unit: str | None = None
    detail: str | None = None
    weight: float = 1.0

    def encode(self) -> tuple[Any, ...]:
        """A plain tuple, cheap to pickle through a process queue."""
        return (
            self.task_index,
            self.path,
            self.op,
            self.done,
            self.total,
            self.label,
            self.unit,
            self.detail,
            self.weight,
        )

    @classmethod
    def decode(cls, raw: Sequence[Any] | WorkerMessage) -> WorkerMessage:
        if isinstance(raw, WorkerMessage):
            return raw
        values = list(raw)
        task_index, path, op = int(values[0]), tuple(values[1]), values[2]
        rest = values[3:]
        return cls(task_index, path, op, *rest)


# ---- the tracker -----------------------------------------------------------


class ProgressTracker:
    """A thread-safe progress tree for one job. No I/O: the job runner's
    writer thread stores :meth:`snapshot` while :attr:`version` moves."""

    def __init__(self, clock: Clock | None = None, *, label: str = "Job", key: str = "job") -> None:
        self._clock: Clock = clock or SYSTEM_CLOCK
        self._lock = threading.RLock()
        self._root = _Node(key, label, None)
        self._floor = 0.0
        #: The highest fraction a snapshot showed: the bar never goes back.
        self._shown = 0.0
        self._version = 0
        self._alive_at: datetime | None = None
        self.root = StepHandle(self, self._root)

    # ---- state -------------------------------------------------------------

    @property
    def version(self) -> int:
        """Moves on every change (heartbeats excluded)."""
        return self._version

    @property
    def started(self) -> bool:
        return self._root.started_at is not None

    def now(self) -> datetime:
        return self._clock.now()

    def start(self, label: str | None = None) -> None:
        """Mark the job running (the root's start time)."""
        with self._lock:
            now = self.now()
            root = self._root
            if label:
                root.label = _cut(label, LABEL_MAX) or root.label
            if root.status == "pending":
                root.status = "running"
                root.started_at = root.started_at or now
            self._alive_at = now
            self._touch(root, now)
        self._after()

    def beat(self) -> None:
        """The process is alive: moves ``alive_at`` only."""
        with self._lock:
            self._alive_at = self.now()

    def floor(self, fraction: float, message: str | None = None) -> None:
        """The legacy ``ctx.progress(fraction, message)``: the overall
        fraction is at least ``fraction`` and ``message`` is the root's
        detail. Without steps the tree is just the root, as before."""
        with self._lock:
            try:
                value = float(fraction)
            except (TypeError, ValueError):
                value = 0.0
            self._floor = min(1.0, max(0.0, value))
            self._root.detail = _cut(message, DETAIL_MAX)
            self._touch(self._root, self.now())
        self._after()

    def freeze(self, outcome: JobOutcome) -> None:
        """Close the tree when the job ends (design section 2.6)."""
        with self._lock:
            now = self.now()
            _freeze_nodes(self._root, outcome, now)
            self._touch(self._root, now)

    # ---- reporter internals ------------------------------------------------

    def _touch(self, node: _Node, now: datetime) -> None:
        """Called with the lock held after ``node`` changed."""
        n: _Node | None = node
        while n is not None:
            n.updated_at = now
            n = n.parent
        self._version += 1
        self._changed(node)

    def _changed(self, node: _Node) -> None:
        """Hook, lock held: ``node`` changed."""

    def _after(self) -> None:
        """Hook, lock released: a change just finished."""

    def step_open(
        self,
        parent: _Node,
        key: str,
        label: str | None,
        total: int | None,
        unit: str | None,
        weight: float | None,
        detail: str | None,
    ) -> StepHandle:
        if parent.depth >= MAX_DEPTH:
            return _FoldedHandle(self, parent, label or key, total, unit)
        with self._lock:
            now = self.now()
            if parent.status == "pending":
                parent.status = "running"
                parent.started_at = parent.started_at or now
            node = parent.index.get(str(key))
            if node is None:
                node = parent.add(_Node(key, label or key, parent, weight=weight or 1.0))
            else:
                if label:
                    node.label = _cut(label, LABEL_MAX) or node.label
                if weight is not None:
                    node.weight = float(weight)
                node.done = 0
                node.finished_at = None
            node.status = "running"
            node.started_at = now
            node.total = None if total is None else max(0, int(total))
            node.unit = unit
            node.detail = _cut(detail, DETAIL_MAX)
            self._touch(node, now)
        self._after()
        return StepHandle(self, node)

    def step_advance(self, node: _Node, n: int) -> None:
        with self._lock:
            node.done += int(n)
            self._touch(node, self.now())
        self._after()

    def step_update(
        self,
        node: _Node,
        *,
        done: int | None,
        total: int | None,
        unit: str | None,
        label: str | None,
        detail: str | None,
    ) -> None:
        with self._lock:
            if done is not None:
                node.done = int(done)
            if total is not None:
                node.total = max(0, int(total))
            if unit is not None:
                node.unit = unit
            if label is not None:
                node.label = _cut(label, LABEL_MAX) or node.label
            if detail is not None:
                node.detail = _cut(detail, DETAIL_MAX)
            self._touch(node, self.now())
        self._after()

    def step_detail(self, node: _Node, text: str | None) -> None:
        with self._lock:
            node.detail = _cut(text, DETAIL_MAX)
            self._touch(node, self.now())
        self._after()

    def step_plan(self, parent: _Node, items: Iterable[PlanItem]) -> None:
        with self._lock:
            for item in items:
                key, label = str(item[0]), str(item[1])
                weight = float(item[2]) if len(item) > 2 else 1.0  # type: ignore[misc]
                node = parent.index.get(key)
                if node is None:
                    parent.add(_Node(key, label, parent, weight=weight))
                elif node.status == "pending":
                    node.label = _cut(label, LABEL_MAX) or node.label
                    node.weight = weight
            self._touch(parent, self.now())
        self._after()

    def step_child_status(self, parent: _Node, key: str, status: StepStatus) -> None:
        node = parent.index.get(str(key))
        if node is None:
            with self._lock:
                node = parent.index.get(str(key)) or parent.add(_Node(key, key, parent))
        self.step_finish(node, status)

    def step_finish(self, node: _Node, status: StepStatus) -> None:
        if status not in STEP_STATUSES:
            raise ValueError(f"unknown step status {status!r}")
        with self._lock:
            now = self.now()
            node.status = status
            if status in FINISHED:
                node.finished_at = now
                if status == "done" and node.depth >= COLLAPSE_DEPTH and node.children:
                    node.children = []
                    node.index = {}
                    node.hidden_done = 0
                    node.hidden_weight = 0.0
            elif status == "running":
                node.started_at = node.started_at or now
                node.finished_at = None
            self._touch(node, now)
            if node.parent is not None and status in FINISHED:
                _prune(node.parent)
        self._after()

    def step_exit(self, node: _Node, exc: BaseException | None) -> None:
        if node.status not in ("running", "pending"):
            return
        if exc is None:
            self.step_finish(node, "done")
        elif isinstance(exc, Exception):
            self.step_finish(node, "failed")
        else:  # JobCancelled, KeyboardInterrupt: a stop, not an error
            self.step_finish(node, "cancelled")

    # ---- worker messages ---------------------------------------------------

    def apply(
        self,
        messages: WorkerMessage | Sequence[Any],
        *,
        at: StepHandle | None = None,
    ) -> None:
        """Merge worker messages under ``at`` (default the root): each lands
        on ``task-{task_index}`` and the ``path`` below it. Missing nodes
        are created, so messages may arrive coalesced or out of order."""
        if isinstance(messages, WorkerMessage):
            batch: list[WorkerMessage] = [messages]
        elif not messages:
            return
        elif isinstance(messages[0], int):  # one encoded tuple
            batch = [WorkerMessage.decode(messages)]
        else:
            batch = [WorkerMessage.decode(m) for m in messages]
        if not batch:
            return
        anchor = self._root if at is None or not at.active else at.node
        with self._lock:
            now = self.now()
            for msg in batch:
                self._apply_one(anchor, msg, now)
        self._after()

    def _apply_one(self, anchor: _Node, msg: WorkerMessage, now: datetime) -> None:
        keys = [f"task-{msg.task_index}", *msg.path]
        node = anchor
        for depth, key in enumerate(keys):
            if node.depth >= MAX_DEPTH:
                text = msg.label or key
                if msg.total is not None:
                    text += f": {msg.done:,} of {msg.total:,}"
                    if msg.unit:
                        text += f" {plural(msg.unit, msg.total)}"
                node.detail = _cut(text, DETAIL_MAX)
                self._touch(node, now)
                return
            child = node.index.get(key)
            last = depth == len(keys) - 1
            if child is None:
                default = msg.label if last else None
                if default is None and depth == 0:
                    default = f"Task {msg.task_index + 1}"
                child = node.add(_Node(key, default or key, node))
                child.status = "running"
                child.started_at = now
            node = child
        if msg.label:
            node.label = _cut(msg.label, LABEL_MAX) or node.label
        node.done = int(msg.done)
        node.total = None if msg.total is None else max(0, int(msg.total))
        node.unit = msg.unit
        node.detail = _cut(msg.detail, DETAIL_MAX)
        node.weight = float(msg.weight)
        op = msg.op if msg.op in STEP_STATUSES else "running"
        if op == "running":
            node.started_at = node.started_at or now
            node.finished_at = None
        elif op in FINISHED:
            node.started_at = node.started_at or now
            node.finished_at = node.finished_at or now
        node.status = op
        self._touch(node, now)
        if op in FINISHED and node.parent is not None:
            _prune(node.parent)

    # ---- the document --------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        """The ``JobProgress`` document (design section 2.1), under the size cap."""
        with self._lock:
            now = self.now()
            root = _render(self._root, now)
            if self._root.status == "running":
                # a step that runs again, or a later plan, makes the roll-up smaller
                self._shown = max(root["fraction"], self._floor, self._shown)
                root["fraction"] = self._shown
            doc: dict[str, Any] = {
                "version": DOCUMENT_VERSION,
                "root": root,
                "fraction": root["fraction"],
                "eta_seconds": None,
                "eta_basis": None,
                "active_path": [],
                "updated_at": root["updated_at"],
                "alive_at": _iso(self._alive_at),
            }
            if self._root.status == "running":
                doc["active_path"] = _active_path(root)
                doc["eta_seconds"], doc["eta_basis"] = _overall_eta(self._root, root, now)
        return fit_document(doc)


# ---- rendering -------------------------------------------------------------


def _seconds(start: datetime | None, end: datetime) -> float:
    return 0.0 if start is None else max(0.0, (end - start).total_seconds())


def _render(node: _Node, now: datetime) -> dict[str, Any]:
    children = [_render(c, now) for c in node.children]
    status = node.status
    partial = sum(c["fraction"] for c in children if c["status"] == "running")
    if status in ("done", "skipped"):
        fraction = 1.0
    elif status == "pending":
        fraction = 0.0
    else:
        if node.total is not None and (children or node.hidden_done):
            fraction = (node.done + partial) / node.total if node.total > 0 else 0.0
        elif children or node.hidden_weight:
            weights = sum(c["weight"] for c in children) + node.hidden_weight
            covered = sum(c["weight"] * c["fraction"] for c in children) + node.hidden_weight
            fraction = covered / weights if weights > 0 else 0.0
        elif node.total is not None:
            fraction = node.done / node.total if node.total > 0 else 0.0
        else:
            fraction = 0.0
        if status == "running":
            fraction = min(fraction, RUNNING_CAP)
        fraction = min(1.0, max(0.0, fraction))
    eta = None
    if status == "running" and node.total:
        units = float(node.done) + (partial if children else 0.0)
        elapsed = _seconds(node.started_at, now)
        if node.done >= STEP_ETA_MIN_UNITS and elapsed >= STEP_ETA_MIN_SECONDS and units > 0:
            eta = max(0.0, elapsed / units * (node.total - units))
    return {
        "key": node.key,
        "label": node.label,
        "status": status,
        "done": node.done,
        "total": node.total,
        "unit": node.unit,
        "weight": node.weight,
        "fraction": fraction,
        "started_at": _iso(node.started_at),
        "finished_at": _iso(node.finished_at),
        "updated_at": _iso(node.updated_at),
        "eta_seconds": eta,
        "detail": node.detail,
        "hidden_done": node.hidden_done,
        "children": children,
    }


def _path_entry(node: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": node["key"],
        "label": node["label"],
        "status": node["status"],
        "done": node["done"],
        "total": node["total"],
        "unit": node["unit"],
        "detail": node["detail"],
        "fraction": node["fraction"],
        "eta_seconds": node["eta_seconds"],
        "started_at": node["started_at"],
    }


def _active_path(root: dict[str, Any]) -> list[dict[str, Any]]:
    path: list[dict[str, Any]] = []
    node = root
    while True:
        running = next((c for c in node["children"] if c["status"] == "running"), None)
        if running is None:
            return path
        path.append(_path_entry(running))
        node = running


def _overall_eta(
    root: _Node, rendered: dict[str, Any], now: datetime
) -> tuple[float | None, str | None]:
    if root.status != "running" or root.started_at is None:
        return None, None
    # An indeterminate step younger than its finished siblings' average:
    # nothing tells how long it will take yet.
    node = root
    while True:
        running = next((c for c in node.children if c.status == "running"), None)
        if running is None:
            break
        if running.total is None and not running.children and node.total is None:
            spans = [
                (c.finished_at - c.started_at).total_seconds()
                for c in node.children
                if c is not running and c.status == "done" and c.started_at and c.finished_at
            ]
            if spans and _seconds(running.started_at, now) < sum(spans) / len(spans):
                return None, None
        node = running
    stage_index = next((i for i, c in enumerate(root.children) if c.status == "running"), None)
    if stage_index is not None:
        later = [
            c for c in root.children[stage_index + 1 :] if c.status == "pending" and c.weight > 0
        ]
        stage_eta = rendered["children"][stage_index]["eta_seconds"]
        if not later and stage_eta is not None:
            return stage_eta, "step"
    fraction = rendered["fraction"]
    elapsed = _seconds(root.started_at, now)
    if fraction >= ROUGH_ETA_MIN_FRACTION and elapsed >= ROUGH_ETA_MIN_SECONDS:
        return elapsed * (1.0 - fraction) / fraction, "rough"
    return None, None


# ---- size cap --------------------------------------------------------------


def _size(doc: dict[str, Any]) -> int:
    return len(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


Doc = dict[str, Any]


def _kids(node: Doc) -> list[Doc]:
    return cast(list[Doc], node.get("children") or [])


def _trim_keep_last(node: Doc) -> None:
    finished = [c for c in _kids(node) if c["status"] in FINISHED]
    finished.sort(key=lambda c: str(c["finished_at"] or ""))
    drop: set[int] = set()
    if len(finished) > KEEP_FINISHED:
        drop = {id(c) for c in finished[:-KEEP_FINISHED]}
    if drop:
        node["hidden_done"] += len(drop)
        node["children"] = [c for c in _kids(node) if id(c) not in drop]
    for child in _kids(node):
        _trim_keep_last(child)


def _trim_idle(node: Doc) -> None:
    for child in _kids(node):
        if child["status"] != "running":
            child["detail"] = None
            grand = _kids(child)
            if grand:
                child["hidden_done"] += sum(1 for c in grand if c["status"] in FINISHED)
                child["children"] = []
        else:
            _trim_idle(child)


def _trim_to_active(node: Doc, top: bool = True) -> None:
    keep: list[Doc] = []
    for child in _kids(node):
        if child["status"] == "running":
            _trim_to_active(child, False)
            keep.append(child)
        elif top:
            keep.append(child)
        elif child["status"] in FINISHED:
            node["hidden_done"] += 1
    node["children"] = keep


_TRIMS: tuple[Callable[[Doc], None], ...] = (_trim_keep_last, _trim_idle, _trim_to_active)


def fit_document(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` trimmed until its compact JSON fits :data:`MAX_DOCUMENT_BYTES`:
    keep the last finished children, then drop idle subtrees, then keep only
    the stages and the active path."""
    if _size(doc) <= MAX_DOCUMENT_BYTES:
        return doc
    for trim in _TRIMS:
        trim(doc["root"])
        if _size(doc) <= MAX_DOCUMENT_BYTES:
            return doc
    doc["root"]["children"] = []
    return doc


# ---- freezing --------------------------------------------------------------

_RUNNING_TO: dict[str, str] = {
    "succeeded": "done",
    "failed": "failed",
    "cancelled": "cancelled",
}


def _freeze_nodes(root: _Node, outcome: JobOutcome, now: datetime) -> None:
    end = _RUNNING_TO.get(outcome, "failed")
    for node in root.walk():
        if node.status == "running" or (node is root and node.status == "pending"):
            node.status = end
            node.finished_at = node.finished_at or now
            node.started_at = node.started_at or (now if node is root else None)
        elif node.status == "pending" and outcome == "succeeded":
            node.status = "skipped"


def freeze_snapshot(
    doc: dict[str, Any], outcome: JobOutcome, *, now: datetime | None = None
) -> dict[str, Any]:
    """A stored document closed for a job that ended ``outcome``: running
    nodes become done, failed or cancelled; pending ones are skipped on
    success; ETAs and the active path are cleared. ``doc`` is not changed."""
    out = copy.deepcopy(doc)
    end = _RUNNING_TO.get(outcome, "failed")
    stamp = _iso(now)

    def visit(node: dict[str, Any], is_root: bool) -> None:
        if node.get("status") == "running" or (is_root and node.get("status") == "pending"):
            node["status"] = end
            node["finished_at"] = node.get("finished_at") or stamp
        elif node.get("status") == "pending" and outcome == "succeeded":
            node["status"] = "skipped"
        if node["status"] in ("done", "skipped"):
            node["fraction"] = 1.0
        node["eta_seconds"] = None
        for child in _kids(node):
            visit(child, False)

    root = out.get("root")
    if isinstance(root, dict):
        top = cast(Doc, root)
        visit(top, True)
        out["fraction"] = top.get("fraction", out.get("fraction", 0.0))
    out["eta_seconds"] = None
    out["eta_basis"] = None
    out["active_path"] = []
    return out


# ---- the ambient API -------------------------------------------------------


class _Binding:
    """Binds a step as the current one for a ``with`` block."""

    __slots__ = ("_handle", "_token", "_value")

    def __init__(self, handle: StepHandle, value: Any) -> None:
        self._handle = handle
        self._value = value
        self._token: Token[StepHandle | None] | None = None

    def __enter__(self) -> Any:
        self._token = _CURRENT.set(self._handle)
        return self._value

    def __exit__(self, *exc: object) -> None:
        if self._token is not None:
            with suppress(ValueError):
                _CURRENT.reset(self._token)


def tracking(tracker: ProgressTracker) -> _Binding:
    """``with tracking(tracker):`` binds ``tracker``'s root as the current
    step for the block (and yields the tracker)."""
    return _Binding(tracker.root, tracker)


def bound(handle: StepHandle) -> _Binding:
    """``with bound(handle):`` binds ``handle`` as the current step for the
    block, for work handed to another thread (yields the handle)."""
    return _Binding(handle, handle)


def current() -> StepHandle:
    """The innermost running step, or a no-op handle when nothing listens."""
    return _CURRENT.get() or NOOP


def plan(items: Iterable[PlanItem]) -> None:
    """Declare upcoming children of the current step as ``pending``."""
    current().plan(items)


class _StepScope:
    __slots__ = ("_args", "_handle", "_parent", "_token")

    def __init__(self, parent: StepHandle, args: tuple[Any, ...]) -> None:
        self._parent = parent
        self._args = args
        self._handle: StepHandle = NOOP
        self._token: Any = None

    def __enter__(self) -> StepHandle:
        if not self._parent.active:
            return NOOP
        key, label, total, unit, weight, detail = self._args
        self._handle = self._parent.child(
            key, label, total=total, unit=unit, weight=weight, detail=detail
        )
        self._token = _CURRENT.set(self._handle)
        return self._handle

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> None:
        if self._token is not None:
            # Exited in another context: leave that context's binding alone.
            with suppress(ValueError):
                _CURRENT.reset(self._token)
        handle = self._handle
        if handle.active and not isinstance(handle, _FoldedHandle):
            handle.tracker.step_exit(handle.node, exc)


def step(
    key: str,
    label: str | None = None,
    *,
    total: int | None = None,
    unit: str | None = None,
    weight: float | None = None,
    detail: str | None = None,
    tracker: ProgressTracker | None = None,
) -> _StepScope:
    """A child of the current step for the ``with`` block, bound as the
    current step inside it. It ends ``done``, ``failed`` when an exception
    leaves it, or ``cancelled`` for a ``BaseException`` that is not an
    ``Exception`` (``JobCancelled``). With no tracker bound it is a no-op.
    ``tracker`` opens it under that tracker's current step (its root when
    another tracker or none is bound)."""
    parent = current()
    if tracker is not None and (not parent.active or parent.tracker is not tracker):
        parent = tracker.root
    return _StepScope(parent, (key, label, total, unit, weight, detail))


# ---- worker side -----------------------------------------------------------


class WorkerReporter(ProgressTracker):
    """The ambient tracker inside a pool worker process. Top-level steps
    named ``task-{i}`` are tasks; whatever happens under them is sent to the
    parent as :class:`WorkerMessage` batches through ``send`` (a process
    queue's ``put``), at most once per ``min_interval`` seconds, and at once
    when a task ends, so the parent always gets a task's final state. A
    change held back by the interval goes out when the interval ends, even
    when nothing else moves (REQ-LAB-PERF-3). A task
    that reports nothing inside itself (no children, count or detail) sends
    nothing. ``send`` failures are swallowed: progress never fails a task."""

    def __init__(
        self,
        send: Callable[[list[WorkerMessage]], Any],
        *,
        clock: Clock | None = None,
        min_interval: float = 0.25,
    ) -> None:
        super().__init__(clock, label="worker", key="worker")
        self._send = send
        self._min_interval = float(min_interval)
        self._dirty: dict[int, _Node] = {}
        self._urgent = False
        self._last_flush: datetime | None = None
        #: Sends held-back changes once the interval ends.
        self._trailing: threading.Timer | None = None
        self.start()

    def _changed(self, node: _Node) -> None:
        if node is self._root:
            return
        self._dirty[id(node)] = node
        if node.parent is self._root and node.status in FINISHED:
            self._urgent = True

    def _after(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            now = self.now()
            due = (
                self._urgent
                or self._last_flush is None
                or (now - self._last_flush).total_seconds() >= self._min_interval
            )
            if not due:
                self._arm(now)
                return
            batch = self._collect()
            self._dirty.clear()
            self._urgent = False
            self._last_flush = now
            if self._trailing is not None:
                self._trailing.cancel()
                self._trailing = None
        if batch:
            with suppress(Exception):  # never fail the task over progress
                self._send(batch)

    def _arm(self, now: datetime) -> None:
        """Send the held-back changes when the interval ends (under the lock)."""
        if self._trailing is not None or self._last_flush is None:
            return
        wait = self._min_interval - (now - self._last_flush).total_seconds()
        timer = threading.Timer(max(0.0, wait), self._send_held)
        timer.daemon = True
        self._trailing = timer
        timer.start()

    def _send_held(self) -> None:
        with self._lock:
            self._trailing = None
        self._after()

    def flush(self) -> None:
        """Send whatever changed since the last batch now."""
        with self._lock:
            self._urgent = True
        self._after()

    def _collect(self) -> list[WorkerMessage]:
        nodes: dict[int, _Node] = {}
        for node in self._dirty.values():
            chain: list[_Node] = []
            n: _Node | None = node
            while n is not None and n is not self._root:
                chain.append(n)
                n = n.parent
            if n is None or not chain:
                continue  # detached (pruned) node
            task = chain[-1]
            if _task_index(task.key) is None:
                continue
            substantive = bool(task.children) or task.total is not None or bool(task.detail)
            if node is task and not substantive and not task.sent:
                continue
            nodes[id(node)] = node
            for ancestor in chain[1:]:
                if not ancestor.sent:
                    nodes[id(ancestor)] = ancestor
        ordered = sorted(
            nodes.values(),
            key=lambda n: (n.parent is self._root and n.status in FINISHED, n.depth),
        )
        out: list[WorkerMessage] = []
        for node in ordered:
            node.sent = True
            keys: list[str] = []
            n = node
            while n.parent is not self._root and n.parent is not None:
                keys.append(n.key)
                n = n.parent
            index = _task_index(n.key)
            if index is None:
                continue
            out.append(
                WorkerMessage(
                    task_index=index,
                    path=tuple(reversed(keys)),
                    op=node.status,  # type: ignore[arg-type]
                    done=node.done,
                    total=node.total,
                    label=node.label,
                    unit=node.unit,
                    detail=node.detail,
                    weight=node.weight,
                )
            )
        return out


def _task_index(key: str) -> int | None:
    if not key.startswith("task-"):
        return None
    try:
        return int(key[5:])
    except ValueError:
        return None


# ---- words -----------------------------------------------------------------


def _plural(unit: str, n: int) -> str:
    """``unit`` for ``n`` things, as the console says it (``plural`` in
    ``web/src/app/shared/progress-words.ts``)."""
    if n == 1:
        return unit
    if len(unit) > 1 and unit.endswith("y") and unit[-2] not in "aeiou":
        return f"{unit[:-1]}ies"
    if unit.endswith(("s", "x", "z", "ch", "sh")):
        return f"{unit}es"
    return f"{unit}s"


def progress_sentence(doc: dict[str, Any] | None) -> str | None:
    """The active path as one sentence ("Tuning: 6 of 20 trials, 2 of 5
    folds"), or the root's detail when no step runs. Written to the old
    ``jobs.progress_message`` column. Counts are units done, the same
    words as the console's progress lines, so the sentence and the bar
    never disagree (a stuck first day reads "0 of 14 days", not "day 1")."""
    if not doc:
        return None
    path = cast(list[Doc], doc.get("active_path") or [])
    root = cast(Doc, doc.get("root") or {})
    if not path:
        detail = root.get("detail")
        return None if detail is None else str(detail)
    parts: list[str] = []
    counted_before = False
    for i, entry in enumerate(path):
        if i > 0 and not counted_before:
            parts.append(str(entry.get("label") or entry.get("key")))
        total = cast(int | None, entry.get("total"))
        if total:
            done = int(entry.get("done") or 0)
            unit = str(entry.get("unit") or "step")
            parts.append(f"{min(done, int(total)):,} of {int(total):,} {_plural(unit, int(total))}")
        if entry.get("detail"):
            parts.append(str(entry["detail"]))
        counted_before = bool(total)
    head = str(path[0].get("label") or path[0].get("key"))
    return head if not parts else f"{head}: {', '.join(parts)}"


def parse_document(raw: str | None) -> dict[str, Any] | None:
    """A stored ``progress_json`` value as a dict, ``None`` when empty or
    unreadable."""
    if not raw:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    out = cast(Doc, doc)
    return out if isinstance(out.get("root"), dict) else None


__all__ = [
    "DOCUMENT_VERSION",
    "MAX_DOCUMENT_BYTES",
    "NOOP",
    "JobOutcome",
    "ProgressTracker",
    "StepHandle",
    "StepStatus",
    "WorkerMessage",
    "WorkerReporter",
    "bound",
    "current",
    "fit_document",
    "freeze_snapshot",
    "parse_document",
    "plan",
    "plural",
    "progress_sentence",
    "step",
    "tracking",
]
