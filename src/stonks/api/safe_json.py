"""The one JSON serialization point of the API (REQ-API-CORE-15).

JSON has no ``NaN`` or ``Infinity`` (RFC 8259), yet research results hold
them (an empty Sharpe, a ratio over zero). Starlette's ``JSONResponse``
refuses them with a 500. :class:`SafeJSONResponse` writes strict JSON and
turns every non-finite number into ``null``.

Every router is built with ``route_class=SafeJSONRoute`` (and the app's own
router uses it too). A route left on the default ``JSONResponse`` gets
:class:`SafeJSONResponse` instead, still as FastAPI's default placeholder,
so typed routes keep the fast path: Pydantic dumps their models straight
to JSON and already writes a non-finite float as ``null``. Untyped routes
(plain dicts) and problem details come through :meth:`SafeJSONResponse.render`.
A guard test walks the route table so a new router cannot skip it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi.datastructures import Default, DefaultPlaceholder
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute

from stonks.core.finite import finite

__all__ = ["SafeJSONResponse", "SafeJSONRoute", "finite"]


def _dumps(content: Any) -> bytes:
    return json.dumps(
        content, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")
    ).encode("utf-8")


class SafeJSONResponse(JSONResponse):
    """Strict JSON: non-finite numbers are written as ``null``."""

    def render(self, content: Any) -> bytes:
        try:
            return _dumps(content)
        except ValueError:  # a NaN or Infinity somewhere: the slow path only then
            return _dumps(finite(content))


_JSON_DEFAULT = Default(JSONResponse)
_SAFE_DEFAULT = Default(SafeJSONResponse)


class SafeJSONRoute(APIRoute):
    """An ``APIRoute`` whose default response class is
    :class:`SafeJSONResponse`. A route that names its own class keeps it."""

    def __init__(
        self,
        path: str,
        endpoint: Callable[..., Any],
        *,
        response_class: type[Response] | DefaultPlaceholder = _JSON_DEFAULT,
        **kwargs: Any,
    ) -> None:
        if isinstance(response_class, DefaultPlaceholder) and response_class.value is JSONResponse:
            response_class = _SAFE_DEFAULT
        super().__init__(path, endpoint, response_class=response_class, **kwargs)
