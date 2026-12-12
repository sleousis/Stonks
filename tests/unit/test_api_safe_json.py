"""REQ-API-CORE-15: no JSON response holds NaN or Infinity. The one
serialization point (:mod:`stonks.api.safe_json`) turns every non-finite
number into ``null`` instead of failing the request."""

from __future__ import annotations

import json
import math

import numpy as np
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from stonks.api.safe_json import SafeJSONResponse, SafeJSONRoute, finite


def test_finite_replaces_non_finite_numbers_at_any_depth():
    raw = {
        "sharpe": math.nan,
        "ratio": math.inf,
        "worst": -math.inf,
        "np": np.float64("nan"),
        "rows": [1.5, math.nan, (math.inf, 2)],
        "nested": {"x": {"y": [math.nan]}},
        "fine": 0.25,
        "text": "nan",
    }
    assert finite(raw) == {
        "sharpe": None,
        "ratio": None,
        "worst": None,
        "np": None,
        "rows": [1.5, None, [None, 2]],
        "nested": {"x": {"y": [None]}},
        "fine": 0.25,
        "text": "nan",
    }


def test_the_response_renders_strict_json():
    body = SafeJSONResponse({"a": math.nan, "b": [math.inf, 1.0]}).body
    assert json.loads(body, parse_constant=_refuse) == {"a": None, "b": [None, 1.0]}


def test_a_finite_payload_is_unchanged():
    body = SafeJSONResponse({"a": 1.5, "b": ["é", None]}).body
    assert json.loads(body) == {"a": 1.5, "b": ["é", None]}


class _Model(BaseModel):
    value: float | None


def test_house_routers_answer_null_for_dicts_and_models():
    router = APIRouter(route_class=SafeJSONRoute)

    @router.get("/dict")
    def as_dict() -> dict[str, object]:
        return {"sharpe": math.nan, "rows": [math.inf]}

    @router.get("/untyped")
    def untyped():  # type: ignore[no-untyped-def]  # no response model on purpose
        return {"sharpe": math.nan}

    @router.get("/model")
    def as_model() -> _Model:
        return _Model(value=math.nan)

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    for path, expected in (
        ("/dict", {"sharpe": None, "rows": [None]}),
        ("/untyped", {"sharpe": None}),
        ("/model", {"value": None}),
    ):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert json.loads(resp.text, parse_constant=_refuse) == expected


def _refuse(token: str) -> object:
    raise AssertionError(f"non-standard JSON constant {token}")


def test_chat_stream_frames_write_null_for_non_finite_numbers():
    from stonks.assistant.agui import sse_frame

    frame = sse_frame({"type": "CUSTOM", "seq": 3, "value": {"sharpe": math.nan}})
    data = frame.split("data: ", 1)[1].strip()
    assert json.loads(data, parse_constant=_refuse)["value"] == {"sharpe": None}
