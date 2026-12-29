"""``[lab.parallel]`` settings, a leaf module.

Pydantic only, so :mod:`stonks.config` loads them without numpy, pandas or
DuckDB (performance plan row 4). :mod:`stonks.lab.parallel` re-exports them.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

#: Cap on ``ParallelSettings(max_workers=0)``: past this, process start-up
#: and snapshot opening cost more than the extra workers bring.
MAX_AUTO_WORKERS = 32


class ParallelSettings(BaseModel):
    """How lab work spreads over processes (``[lab.parallel]``)."""

    model_config = ConfigDict(frozen=True)

    #: Worker processes; 0 means every core (:func:`default_max_workers`,
    #: capped at :data:`MAX_AUTO_WORKERS`), 1 runs in-process.
    max_workers: int = Field(default=0, ge=0)
    #: BLAS/OpenMP threads per worker.
    blas_threads: int = Field(default=1, ge=1)
    #: Peak memory of one worker in GB (docs/operations.md has measured
    #: sizes). The pool starts at most the workers that fit in the machine's
    #: memory less ``memory_reserve_gb`` (at least one); 0 turns the memory
    #: cap off.
    worker_memory_gb: float = Field(default=2.0, ge=0.0)
    #: Memory kept for the app, the OS and the parent process, in GB. Env:
    #: ``STONKS_LAB_MEMORY_RESERVE_GB`` (the lab worker's container).
    memory_reserve_gb: float = Field(default=8.0, ge=0.0)

    def resolved_workers(self) -> int:
        from stonks.lab.parallel import resolve_max_workers

        if self.max_workers == 0:
            workers = min(MAX_AUTO_WORKERS, resolve_max_workers(None))
        else:
            workers = self.max_workers
        cap = self.memory_cap()
        return workers if cap is None else min(workers, cap)

    def memory_cap(self) -> int | None:
        """The workers that fit in memory (at least 1), or ``None`` when the
        cap is off or the machine's memory is unknown. In a container the
        memory is the container's limit."""
        if self.worker_memory_gb <= 0:
            return None
        from stonks.lab.parallel import physical_memory_bytes

        total = physical_memory_bytes()
        if total is None:
            return None
        free_gb = total / 1024**3 - self.memory_reserve_gb
        return max(1, int(free_gb // self.worker_memory_gb))

    def workers_within(self, limit: int | None) -> int | None:
        """The workers whose memory fits in ``limit`` bytes (at least 1), or
        ``None`` when the cap is off or there is no limit."""
        if self.worker_memory_gb <= 0 or limit is None:
            return None
        return max(1, int(limit / 1024**3 // self.worker_memory_gb))
