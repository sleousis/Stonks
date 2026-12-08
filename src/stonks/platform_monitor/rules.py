"""Hysteresis: a level turns on after its hold time past the trigger and
turns off back past the clear level, so one spike never flips a state."""

from __future__ import annotations

from typing import Literal

from stonks.platform_monitor.settings import MetricRule, Threshold

__all__ = ["Level", "PartState", "RuleState", "worst"]

PartState = Literal["up", "degraded", "down", "off", "unknown"]
_RANK: dict[str, int] = {"off": 0, "up": 1, "unknown": 2, "degraded": 3, "down": 4}


def worst(*states: PartState) -> PartState:
    """The most severe state; ``off`` only when every one is off."""
    if not states:
        return "off"
    return max(states, key=lambda s: _RANK[s])


class Level:
    def __init__(self, threshold: Threshold, above: bool) -> None:
        self.threshold = threshold
        self.above = above
        self.active = False
        self._since: float | None = None

    def _past(self, value: float, level: float) -> bool:
        return value > level if self.above else value < level

    def update(self, value: float | None, now: float) -> bool:
        """Feed one value. ``None`` (no reading) keeps the current state."""
        if value is None:
            return self.active
        if self.active:
            back = value <= self.threshold.clear if self.above else value >= self.threshold.clear
            if back:
                self.active = False
                self._since = None
            return self.active
        if self._past(value, self.threshold.trigger):
            if self._since is None:
                self._since = now
            if now - self._since >= self.threshold.hold_seconds:
                self.active = True
        else:
            self._since = None
        return self.active


class RuleState:
    """The live state of one :class:`MetricRule` for one series."""

    def __init__(self, rule: MetricRule) -> None:
        above = rule.direction == "above"
        self.degraded = Level(rule.degraded, above) if rule.degraded else None
        self.down = Level(rule.down, above) if rule.down else None

    def update(self, value: float | None, now: float) -> PartState:
        down = self.down.update(value, now) if self.down else False
        degraded = self.degraded.update(value, now) if self.degraded else False
        if down:
            return "down"
        if degraded:
            return "degraded"
        return "up"
