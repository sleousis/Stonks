"""REQ-API-CORE-15 guard: every JSON route of the app serializes through
:class:`stonks.api.safe_json.SafeJSONResponse`, so a NaN or Infinity in a
result becomes ``null`` instead of a 500 or invalid JSON."""

from __future__ import annotations

from fastapi.datastructures import DefaultPlaceholder
from fastapi.responses import JSONResponse

from stonks.api import create_app
from stonks.api.safe_json import SafeJSONResponse
from stonks.app.context import AppContext
from stonks.app.services import Services
from tests.integration.app.test_api_permissions import _api_routes


def test_every_json_route_uses_the_safe_serializer(settings, seeded, fake_source):
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    app = create_app(settings, services=svc)
    unsafe = []
    routes = _api_routes(app.routes)
    assert routes
    for route in routes:
        cls = route.response_class
        if isinstance(cls, DefaultPlaceholder):
            cls = cls.value
        if issubclass(cls, JSONResponse) and not issubclass(cls, SafeJSONResponse):
            unsafe.append(f"{sorted(route.methods)} {route.path}")
    assert not unsafe, "routes that can emit NaN: " + ", ".join(unsafe)
