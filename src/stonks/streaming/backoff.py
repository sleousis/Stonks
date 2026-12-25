"""Growing waits for whatever a stream tries again: a lost connection, a
failed bar write, a failed refill of a gap."""

from __future__ import annotations

import random

from stonks.streaming.settings import StreamBackoffSettings


class Backoff:
    """``initial * multiplier ** n`` seconds, capped at ``max``, each spread
    by up to ``jitter`` of itself."""

    def __init__(self, settings: StreamBackoffSettings, *, rng: random.Random | None = None):
        self.settings = settings
        self._rng = rng or random.Random()
        self._attempt = 0

    def next_delay(self) -> float:
        s = self.settings
        base = s.initial_seconds * s.multiplier**self._attempt
        if base < s.max_seconds:
            self._attempt += 1
        else:  # stop counting here: the power would overflow after days of failures
            base = s.max_seconds
        if s.jitter:
            base *= 1.0 + self._rng.uniform(-s.jitter, s.jitter)
        return base

    def reset(self) -> None:
        self._attempt = 0
