"""``stonks serve`` for the e2e stack, with every data source swapped for the
canned one (:mod:`tests.e2e.fake_market`), so no request can reach a vendor,
the assistant's model swapped for :mod:`tests.e2e.fake_assistant`, and,
when ``STONKS_E2E_TELEGRAM_LOG`` is set, Telegram swapped for a file
(:mod:`tests.e2e.fake_telegram`). With ``STONKS_E2E_MAIL`` set, account
emails (confirm, reset) count as available and stay queued in
``account_emails`` for the journeys to read: no SMTP server is ever asked.

Started by :func:`tests.e2e.stack.start_server` with the stack root as the
working directory (``config/default.toml`` is read from there) and
``STONKS_E2E_MARKET_END`` naming the last bar date.
"""

from __future__ import annotations

import os
import sys
from datetime import date


def _install_canned_source() -> None:
    import stonks.app.context as context
    import stonks.ingest.sources.registry as registry
    from tests.e2e.fake_market import CannedDataSource, build_market

    market = build_market(date.fromisoformat(os.environ["STONKS_E2E_MARKET_END"]))

    def canned(_cfg: object) -> CannedDataSource:
        return CannedDataSource(market)

    # Every registered id builds the canned source; the app context uses it
    # for ingest, lab ensure and universe ensure alike.
    for source_id in list(registry._FACTORIES):
        registry._FACTORIES[source_id] = canned
    context.AppContext.build_source = lambda self, source_id=None: CannedDataSource(market)


def _install_fake_assistant() -> None:
    """The assistant talks to :class:`KeywordChatModel`, never a model server
    (``[assistant] base_url`` in the stack config only switches it on)."""
    import stonks.app.assistant as assistant
    from tests.e2e.fake_assistant import install

    install(assistant)


def _install_fake_telegram() -> None:
    """With ``STONKS_E2E_TELEGRAM_LOG`` set, every Telegram send lands in
    that file (:mod:`tests.e2e.fake_telegram`), never at Telegram."""
    from tests.e2e.fake_telegram import LOG_ENV, FileTelegramApi

    path = os.environ.get(LOG_ENV)
    if not path:
        return
    import stonks.telegram.bot as bot
    import stonks.telegram.channel as channel

    def fake(*_args: object, **_kwargs: object) -> FileTelegramApi:
        return FileTelegramApi(path)

    channel.HttpTelegramApi = fake  # type: ignore[assignment,misc]
    bot.HttpTelegramApi = fake  # type: ignore[assignment,misc]


MAIL_ENV = "STONKS_E2E_MAIL"
#: Links in queued emails point here; the journeys open the token themselves.
#: HTTPS, as behind ``tailscale serve``: sign-up is Open only with HTTPS and
#: working email (Owner S5).
MAIL_BASE_URL = "https://stonks.e2e.test"


def _install_fake_mailer() -> None:
    """Account emails as on a server with SMTP: sign-up asks to confirm the
    address. Nothing delivers them (no email channel is configured), so each
    stays sealed in ``account_emails`` until a journey reads its link."""
    if not os.environ.get(MAIL_ENV):
        return
    import stonks.app.services as services
    import stonks.signup.mailer as mailer

    def fake() -> mailer.QueuedMailer:
        return mailer.QueuedMailer(
            smtp_configured=lambda: True,
            base_url=lambda: MAIL_BASE_URL,
            box=mailer.env_box,
        )

    mailer.mailer_from_env = fake  # type: ignore[assignment]
    services.mailer_from_env = fake  # type: ignore[assignment]


BROKER_ENV = "STONKS_E2E_BROKER_SECONDS"
#: The ``fake_trading`` account that starts empty, for the live preview benchmark.
EMPTY_BROKER_TOKEN = "e2e-empty-book"


def _install_broker_with_what_if() -> None:
    """With ``STONKS_E2E_BROKER_SECONDS`` set, the ``fake_trading`` broker
    answers what-if requests too, and every call to it takes that long
    (``tools/bench_api.py`` times the live order preview with it)."""
    raw = os.environ.get(BROKER_ENV)
    if raw is None:
        return
    import time

    import stonks.connections.providers.fake as fake
    from stonks.core.types import Order
    from stonks.execution.brokers.base import MarginPreview

    seconds = float(raw)
    book = fake.demo_book()
    book.positions = {account.id: [] for account in book.accounts}
    fake.FAKE_BOOKS[EMPTY_BROKER_TOKEN] = book
    plain_call = fake.FakeTradingConnection.call

    def slow_call(self: fake.FakeTradingConnection, op: str) -> None:
        time.sleep(seconds)
        plain_call(self, op)

    def what_if(self: fake.FakeTrader, order: Order) -> MarginPreview:
        self._conn.call("what_if")
        return MarginPreview(
            client_id=order.client_id or "",
            initial_margin_change=0.0,
            maintenance_margin_change=0.0,
            equity_with_loan_after=10_000.0,
            commission=1.0,
            commission_currency="USD",
        )

    fake.FakeTradingConnection.call = slow_call  # type: ignore[method-assign]
    fake.FakeTrader.what_if = what_if  # type: ignore[attr-defined]


MODEL_UP_ENV = "STONKS_E2E_MODEL_UP"


def _install_model_that_answers_its_ping() -> None:
    """With ``STONKS_E2E_MODEL_UP`` set, the health check of the assistant's
    model says it answers, as the fake one does. Its address is a dead port,
    so the ping alone would call it down."""
    if not os.environ.get(MODEL_UP_ENV):
        return
    from stonks.app.degraded import DegradedService

    DegradedService.assistant_reachable = lambda self: True  # type: ignore[method-assign]


def main(argv: list[str] | None = None) -> None:
    _install_canned_source()
    _install_fake_assistant()
    _install_fake_telegram()
    _install_fake_mailer()
    _install_broker_with_what_if()
    _install_model_that_answers_its_ping()
    from stonks.cli import app

    app(["serve", *(argv if argv is not None else sys.argv[1:])])


if __name__ == "__main__":
    main()
