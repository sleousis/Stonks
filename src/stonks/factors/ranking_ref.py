"""A saved ranking system as text that stands on its own (REQ-LEAD-RANK-2, -6).

A person names a saved system by its id (``rks_...``) or by one version of
it (``rks_...@3``). Both live in the state database, which a backtest
worker, a trading run and a saved strategy file do not read. So the service
that knows the person replaces the id with **frozen text**::

    ranking:{"id":"rks_...","version":3,"name":"...","spec":{...}}

:func:`stonks.factors.registry.resolve_factor` turns that text into a
:class:`~stonks.factors.ranking.RankingFactor` whose id is ``rks_...@3``.
The text holds the whole tree, and each factor's direction, so a later edit
or delete of the system never changes a strategy that was tested with it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from stonks.factors.base import Factor
from stonks.factors.ranking import RankingFactor, RankingSpec
from stonks.factors.registry import FROZEN_PREFIX, RANKING_PREFIX, resolve_factor

__all__ = [
    "FROZEN_PREFIX",
    "MAX_FROZEN_CHARS",
    "RANKING_PREFIX",
    "FactorList",
    "FactorText",
    "FrozenRanking",
    "ranking_ref",
]

#: The most characters of one frozen system (50 factors of 2,000 fit).
MAX_FROZEN_CHARS = 130_000
#: The most characters of a formula a person types.
MAX_FORMULA_CHARS = 2000
#: The most characters of a typed list of factors.
MAX_LIST_CHARS = 20_000

_REF = re.compile(rf"^({RANKING_PREFIX}[0-9a-z]+)(?:@([1-9][0-9]{{0,8}}))?$")


def _short(limit: int) -> Callable[[str], str]:
    def check(value: str) -> str:
        if len(value) > limit and FROZEN_PREFIX not in value:
            raise ValueError(f"at most {limit:,} characters")
        return value

    return check


#: One factor in a request: a library id, a formula, a saved ranking system.
FactorText = Annotated[
    str, Field(min_length=1, max_length=MAX_FROZEN_CHARS), AfterValidator(_short(MAX_FORMULA_CHARS))
]
#: Several of them, separated by commas.
FactorList = Annotated[
    str,
    Field(min_length=1, max_length=4 * MAX_FROZEN_CHARS),
    AfterValidator(_short(MAX_LIST_CHARS)),
]


def ranking_ref(text: str) -> tuple[str, int | None] | None:
    """``(id, version)`` when ``text`` is a saved system's id, with
    ``None`` for the newest version. ``None`` for anything else."""
    match = _REF.match(text.strip())
    if match is None:
        return None
    return match[1], None if match[2] is None else int(match[2])


class FrozenRanking(BaseModel):
    """One version of a saved ranking system, whole."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=rf"^{RANKING_PREFIX}[0-9a-z]{{1,40}}$")
    version: int = Field(ge=1)
    name: str = Field(default="", max_length=80)
    spec: RankingSpec

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def text(self, resolve: Callable[[str], Factor] = resolve_factor) -> str:
        """The frozen text, with the direction of every factor written in."""
        spec = self.spec.model_copy(deep=True)
        signs = RankingFactor(spec, resolve=resolve).signs()
        for i, leaf in enumerate(spec.leaves()):
            leaf.direction = "higher" if signs[i] > 0 else "lower"
        body = self.model_copy(update={"spec": spec}).model_dump(mode="json")
        return FROZEN_PREFIX + json.dumps(body, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def read(cls, text: str) -> FrozenRanking | None:
        """The system in ``text``, ``None`` when it is not frozen text. Text
        that starts like one and is broken raises ``ValueError``."""
        name = text.strip()
        if not name.startswith(FROZEN_PREFIX):
            return None
        if len(name) > MAX_FROZEN_CHARS:
            raise ValueError("this ranking system is too long to read")
        try:
            return cls.model_validate_json(name[len(FROZEN_PREFIX) :])
        except (ValidationError, RecursionError):
            raise ValueError("this is not a whole ranking system") from None

    def factor(self, resolve: Callable[[str], Factor] = resolve_factor) -> RankingFactor:
        return RankingFactor(self.spec, id=self.ref, name=self.name, resolve=resolve)
