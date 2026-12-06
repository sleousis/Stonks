"""The REST API fixtures of ``tests/integration/app`` (a seeded workspace,
the app and its clients), shared by the API tests here."""

from tests.integration.app.conftest import (  # noqa: F401
    app,
    client,
    fake_source,
    remote,
    seeded,
    services,
    settings,
)
