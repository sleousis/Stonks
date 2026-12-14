"""The ``faults`` fixture and the seeded workspace of the app tests."""

from __future__ import annotations

import pytest

from tests.faults.harness import Faults
from tests.integration.app.conftest import (  # noqa: F401  (fixtures)
    app,
    client,
    fake_source,
    remote,
    seeded,
    services,
    settings,
)


@pytest.fixture
def faults(monkeypatch: pytest.MonkeyPatch) -> Faults:
    return Faults(monkeypatch)
