"""Uvicorn entrypoint: ``uvicorn --factory stonks.api.server:app_factory``.

An import-string factory (rather than an app object) is what lets
``stonks serve --reload`` re-import the code in uvicorn's reloader process.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from stonks.api.app import create_app
from stonks.config import configured_secrets, load_settings
from stonks.logging import configure_logging


def app_factory() -> FastAPI:
    from stonks.env_secrets import load_env

    load_env()
    # the API never serves on the looser code defaults (no shipped risk limits)
    settings = load_settings(required=True)
    log = settings.logging
    # Only serve writes the file: one writer, so its rotation is safe.
    configure_logging(
        level=log.level,
        secrets=configured_secrets(settings),
        file=log.file,
        max_mb=log.max_mb,
        files=log.files,
        max_age_days=log.max_age_days,
    )
    # uvicorn's access log prints full URLs, query strings included, which
    # can carry a job stream token; the app logs every request itself
    # (path only, see stonks.api.request_log).
    logging.getLogger("uvicorn.access").disabled = True
    return create_app(settings)
