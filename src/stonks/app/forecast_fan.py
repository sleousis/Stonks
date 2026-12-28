"""ForecastFanService: a model's forecast fan on a ticker page (REQ-ADV-FCAST-13).

The fan is the quantile bands of the next ``horizon`` closes from a
:class:`~stonks.features.forecasters.base.Forecaster`, labelled with the
model, its cutoff and "research only". It is shown to traders and admins
only (Owner ADV7): a viewer sees no fan, because a band drawn past the
last bar reads like advice.

Only models that learn from the context alone (the statistical baselines)
run inside a request. Pretrained models load weights and want the GPU, so
they stay in the lab (ADV6); asking for one here is a plain refusal.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

import pandas as pd
from pydantic import BaseModel, computed_field

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.market import MarketDataService
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.features.forecasters.registry import forecaster_classes

#: Bars ahead a fan reaches by default, and at most.
DEFAULT_HORIZON = 20
MAX_HORIZON = 60
#: Closes behind each fan (about two years of days).
CONTEXT_BARS = 500
DEFAULT_MODEL = "ets"
#: The bands drawn: 10 to 90 and 30 to 70, plus the median.
FAN_LEVELS = (0.1, 0.3, 0.5, 0.7, 0.9)


class ForecastModelView(BaseModel):
    name: str
    description: str


class ForecasterInfo(BaseModel):
    """A forecasting model the lab can run (REQ-ADV-FCAST-12)."""

    name: str
    description: str
    #: SPDX id of the weights' licence; null for a baseline with no weights.
    licence: str | None
    #: The last day the model may have seen; null for baselines.
    cutoff: date | None
    #: ``closes`` for models that read one series, ``ohlcv`` for candles.
    inputs: Literal["closes", "ohlcv"]
    pretrained: bool
    #: The model's packages are installed on this server.
    installed: bool
    #: Why it cannot run here, with the command that installs it or fetches
    #: its weights; null when it can.
    install_hint: str | None
    #: Its weights are in this server's model cache; null for baselines.
    weights_cached: bool | None


def forecaster_catalog() -> list[ForecasterInfo]:
    """Every registered forecaster with what a person needs to pick one.
    Looks only: no model import, no download."""
    from stonks.features.forecasters._pretrained import PretrainedForecaster
    from stonks.features.forecasters.runtime import runtime_settings

    fetches = runtime_settings().download_weights
    out = []
    for name, cls in forecaster_classes().items():
        hint = missing = cls.unavailable_reason()
        cached: bool | None = None
        if issubclass(cls, PretrainedForecaster):
            try:
                absent = cls(local_files_only=True).weights_reason()
                cached = absent is None
            except Exception:  # a model that cannot be described reads as not cached
                absent, cached = None, False
            if not fetches:
                hint = missing or absent
        out.append(
            ForecasterInfo(
                name=name,
                description=cls.description,
                licence=cls.licence or None,
                cutoff=cls.cutoff(),
                inputs="ohlcv" if cls.reads_ohlcv else "closes",
                pretrained=cls.pretrained,
                installed=missing is None,
                install_hint=hint,
                weights_cached=cached,
            )
        )
    return out


class FanStepView(BaseModel):
    #: Bars after the last close (1 is the next bar).
    step: int
    #: The trading day this step lands on (weekdays; crypto every day).
    time: date
    #: The close at each of ``levels``, low to high.
    quantiles: list[float]


class ForecastFanView(BaseModel):
    ticker: str
    model: str
    description: str
    #: The last day the model may have seen; null for baselines that learn
    #: only from this ticker's own closes.
    cutoff: date | None
    research_only: Literal[True] = True
    last_time: date
    last_close: float
    horizon: int
    levels: list[float]
    steps: list[FanStepView]

    @computed_field(description="The last close the fan starts from (REQ-API-CORE-18).")
    @property
    def data_as_of(self) -> date:
        return self.last_time


def fan_models() -> list[ForecastModelView]:
    """The models a ticker page may draw a fan with."""
    return [
        ForecastModelView(name=name, description=cls.description)
        for name, cls in forecaster_classes().items()
        if not cls.pretrained
    ]


class ForecastFanService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._market = MarketDataService(context)

    def models(self, principal: Principal) -> list[ForecastModelView]:
        require(principal, Permission.LAB_RUN)
        return fan_models()

    def fan(
        self,
        principal: Principal,
        ticker: str,
        *,
        model: str = DEFAULT_MODEL,
        horizon: int = DEFAULT_HORIZON,
    ) -> ForecastFanView:
        require(principal, Permission.LAB_RUN)
        classes = forecaster_classes()
        cls = classes.get(model)
        if cls is None:
            raise ValidationError(f"unknown model {model!r}; choose one of {sorted(classes)}")
        if cls.pretrained:
            raise ValidationError(
                f"{model} is a pretrained model and runs only in the lab; "
                f"pick one of {[m.name for m in fan_models()]}"
            )
        if not 1 <= horizon <= MAX_HORIZON:
            raise ValidationError(f"horizon must be between 1 and {MAX_HORIZON}")
        series = self._market.bars(ticker, interval="1d", limit=CONTEXT_BARS)
        closes = [
            (b.timestamp.date(), b.adj_close if b.adj_close is not None else b.close)
            for b in series.bars
        ]
        closes = [(d, c) for d, c in closes if c is not None and c > 0]
        forecaster = cls()
        if len(closes) < forecaster.min_context:
            raise ValidationError(
                f"{ticker} has {len(closes)} daily closes; a fan needs at least "
                f"{forecaster.min_context}"
            )
        context = pd.DataFrame({"close": [c for _, c in closes]})
        forecast = forecaster.predict(context, horizon, FAN_LEVELS)
        last_day = closes[-1][0]
        with self._ctx.lake() as lake:
            asset = lake.get_asset_classes([ticker]).get(ticker)
        days = _next_days(last_day, horizon, every_day=asset == "crypto")
        return ForecastFanView(
            ticker=ticker,
            model=model,
            description=cls.description,
            cutoff=cls.cutoff(),
            last_time=last_day,
            last_close=float(closes[-1][1]),
            horizon=horizon,
            levels=list(forecast.levels),
            steps=[
                FanStepView(
                    step=k + 1,
                    time=days[k],
                    quantiles=[
                        float(forecast.quantiles[i, k]) for i in range(len(forecast.levels))
                    ],
                )
                for k in range(horizon)
            ],
        )


def _next_days(last: date, count: int, *, every_day: bool) -> list[date]:
    out: list[date] = []
    day = last
    while len(out) < count:
        day += timedelta(days=1)
        if every_day or day.weekday() < 5:
            out.append(day)
    return out
