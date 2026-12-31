"""Trained ranking models as factors (REQ-LEAD-RANK-18): a date is scored
only by a version whose data ended a label length before it (P9, P12)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.factors.engine import PanelRequest
from stonks.factors.ranking import RankingFactor, RankingSpec
from stonks.factors.ranking_model import (
    ModelVersionRef,
    RankingModelFactor,
    usable_from,
    version_for,
)
from stonks.factors.registry import resolve_factor
from stonks.features.sessions import is_session
from tests.unit.test_learning_ranker import DATES, UNIVERSE, _closes, _lake


class Sign:
    """A stand-in model: the first factor's rank times ``sign``."""

    def __init__(self, sign: float) -> None:
        self.sign = sign

    def predict(self, x: np.ndarray) -> np.ndarray:
        return self.sign * x[:, 0]


def _version(end: date, sign: float = 1.0, label: int = 22) -> ModelVersionRef:
    return ModelVersionRef(end, label, f"{end}:{sign}", lambda: Sign(sign))


@pytest.fixture(scope="module")
def lake():
    return _lake(_closes())


@pytest.mark.parametrize("label", [1, 6, 22, 64])
def test_a_version_waits_as_many_sessions_as_its_label_spans(label):
    end = date(2024, 3, 28)
    day = usable_from(end, label)
    between = [end + timedelta(days=i) for i in range(1, (day - end).days + 1)]
    assert sum(is_session(d) for d in between) == label and is_session(day)


def test_a_date_takes_the_newest_version_that_was_ready():
    old, new = _version(date(2023, 12, 29)), _version(date(2024, 6, 28))
    ready = usable_from(new.data_end, 22)
    assert version_for([new, old], ready) is new
    assert version_for([new, old], ready - timedelta(days=1)) is old
    assert version_for([new, old], usable_from(old.data_end, 22) - timedelta(days=1)) is None


def _factor(*versions: ModelVersionRef) -> RankingModelFactor:
    return RankingModelFactor("rkm_a", [resolve_factor("ROC20")], versions)


def test_a_past_date_never_sees_a_later_version(lake):
    old, new = _version(date(2023, 12, 29), 1.0), _version(date(2024, 6, 28), -1.0)
    request = PanelRequest(tuple(UNIVERSE), DATES[0].date(), DATES[-1].date(), Interval.DAY_1)
    both = _factor(old, new).panel(lake, request)
    alone = _factor(old).panel(lake, request)
    first, turn = usable_from(old.data_end, 22), usable_from(new.data_end, 22)
    assert both.loc[: pd.Timestamp(first) - pd.Timedelta(days=1)].isna().all().all()
    before = slice(pd.Timestamp(first), pd.Timestamp(turn) - pd.Timedelta(days=1))
    pd.testing.assert_frame_equal(both.loc[before], alone.loc[before])
    assert both.loc[before].notna().any(axis=None)
    after = pd.Timestamp(turn)
    assert np.allclose(both.loc[after:], -alone.loc[after:])


def test_the_live_score_is_the_panels_last_row(lake):
    factor = _factor(_version(date(2024, 6, 28)))
    day = datetime(2024, 9, 30)
    request = PanelRequest(tuple(UNIVERSE), day.date(), day.date(), Interval.DAY_1)
    row = factor.panel(lake, request).loc[pd.Timestamp(day)]
    assert factor.values_at(lake, UNIVERSE, day) == pytest.approx(row.to_dict())
    assert factor.values_at(lake, UNIVERSE, datetime(2024, 7, 1)) == {}


def test_a_new_version_changes_the_systems_cache_key():
    def system(*versions: ModelVersionRef) -> RankingFactor:
        spec = RankingSpec.model_validate({"root": {"children": [{"factor": "rkm_a"}]}})
        return RankingFactor(spec, id="rks_a", resolve=lambda _: _factor(*versions))

    old = _version(date(2023, 12, 29))
    assert system(old).cache_token == system(old).cache_token
    assert system(old).cache_token != system(old, _version(date(2024, 6, 28))).cache_token
