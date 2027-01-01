"""The clock of one chat turn (CHAT-FAIL-1).

A turn ends within its deadline, which runs from the model's first token.
The last part of that time is kept for the answer: work (tool calls and
model calls that may ask for more of them) ends before it, so a turn that
runs long still says what it found and what is missing.
"""

from __future__ import annotations

from collections.abc import Callable

#: The answer never takes more than this share of a turn, so a short
#: deadline still leaves time to work.
ANSWER_SHARE = 1 / 3


class TurnTime:
    def __init__(
        self, seconds: float, *, answer_seconds: float, clock: Callable[[], float]
    ) -> None:
        self._seconds = seconds
        self._answer = min(answer_seconds, seconds * ANSWER_SHARE)
        self._clock = clock
        self._ends: float | None = None
        self._began = clock()
        self._waited = 0.0

    def start(self) -> None:
        """The model's first sign of life: the deadline runs from here."""
        if self._ends is None:
            self._ends = self._clock() + self._seconds

    def exclude(self, seconds: float) -> None:
        """Time that is not the turn's own: a wait for the model behind
        somebody else's answer, or for it to load."""
        self._waited += max(0.0, seconds)
        if self._ends is not None:
            self._ends += max(0.0, seconds)

    def worked(self) -> float:
        """Seconds since the turn began, without the excluded waits."""
        return self._clock() - self._began - self._waited

    def left(self) -> float | None:
        """Seconds to the deadline; None before the first token."""
        return None if self._ends is None else self._ends - self._clock()

    def work_left(self) -> float | None:
        """Seconds until work must stop, so the answer still fits."""
        left = self.left()
        return None if left is None else left - self._answer

    @property
    def work_over(self) -> bool:
        left = self.work_left()
        return left is not None and left <= 0

    @property
    def over(self) -> bool:
        left = self.left()
        return left is not None and left <= 0
