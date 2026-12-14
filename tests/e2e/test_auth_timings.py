"""Sign-in and the calls every console page makes stay fast (REQ-ACCT-OPS-3).

On the e2e stack, at the 95th percentile of 50 calls each:

- sign-in (password) and verify (the second factor) answer within 1 s;
- ``GET /api/auth/me`` and the subscriptions list of a person with 20
  follows answer within 300 ms.

Each sign-in is a person of their own: a TOTP code is good for one step
only, so 50 verifies by one person would wait 25 minutes. The first
sign-in of each person also rehashes the stack's cheap password hash with
the server's own parameters, so the timings carry a real argon2 cost.
"""

from __future__ import annotations

import statistics
import time
import uuid
from collections.abc import Callable, Iterator

import pyotp
import pytest
from playwright.sync_api import APIRequestContext, APIResponse, Playwright

from tests.e2e.conftest import serve_stack
from tests.e2e.stack import ACTIVE_IDS, Person, Stack
from tests.e2e.test_journeys import enrol

pytestmark = pytest.mark.e2e

CALLS = 50
SIGN_IN_BUDGET_S = 1.0
READ_BUDGET_S = 0.3
FOLLOWS = 20


def p95(samples: list[float]) -> float:
    return statistics.quantiles(samples, n=20, method="inclusive")[-1]


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """A stack of its own: the 50 people made here stay off everyone's lists."""
    yield from serve_stack(tmp_path_factory, "timings")


class Client:
    """One person's cookies, sending what the console sends."""

    def __init__(self, request: APIRequestContext) -> None:
        self.request = request

    def call(self, method: str, path: str, body: dict | None = None) -> APIResponse:
        headers: dict[str, str] = {}
        if method != "GET":
            state = self.request.storage_state()
            csrf = next((c["value"] for c in state["cookies"] if c["name"] == "stonks_csrf"), None)
            if csrf:
                headers["X-CSRF-Token"] = csrf
            headers["Idempotency-Key"] = uuid.uuid4().hex
        return self.request.fetch(path, method=method, headers=headers, data=body)

    def timed(self, method: str, path: str, body: dict | None = None) -> tuple[float, APIResponse]:
        start = time.perf_counter()
        resp = self.call(method, path, body)
        return time.perf_counter() - start, resp


@pytest.fixture
def client(playwright: Playwright, stack: Stack) -> Iterator[Callable[[], Client]]:
    opened: list[APIRequestContext] = []

    def make() -> Client:
        ctx = playwright.request.new_context(base_url=stack.base_url)
        opened.append(ctx)
        return Client(ctx)

    yield make
    for ctx in opened:
        ctx.dispose()


def _person(stack: Stack, tag: str) -> Person:
    person = stack.add_person("trader", f"timing-{tag}@e2e.test", f"Tim {tag}")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    return person


def _sign_in(c: Client, person: Person) -> tuple[float, float]:
    login_s, resp = c.timed(
        "POST", "/api/auth/login", {"email": person.email, "password": person.password}
    )
    assert resp.status == 200, resp.text()
    verify_s, resp = c.timed("POST", "/api/auth/mfa/verify", {"code": person.code()})
    assert resp.status == 200, resp.text()
    return login_s, verify_s


def test_sign_in_and_verify_answer_within_a_second(stack, client):
    logins: list[float] = []
    verifies: list[float] = []
    for i in range(CALLS):
        login_s, verify_s = _sign_in(client(), _person(stack, f"sign-{i}"))
        logins.append(login_s)
        verifies.append(verify_s)
    assert p95(logins) <= SIGN_IN_BUDGET_S, f"sign-in p95 {p95(logins):.3f}s"
    assert p95(verifies) <= SIGN_IN_BUDGET_S, f"verify p95 {p95(verifies):.3f}s"


def test_me_and_twenty_follows_answer_within_300_ms(stack, client):
    person = _person(stack, "reads")
    c = client()
    _sign_in(c, person)
    # 20 notify follows: every active strategy on four books of the person's own.
    books = []
    for n in range(FOLLOWS // len(ACTIVE_IDS) + 1):
        made = c.call("POST", "/api/portfolios", {"name": f"Timing book {n}"})
        assert made.status == 201, made.text()
        books.append(made.json()["id"])
    follows = [(sid, pid) for pid in books for sid in ACTIVE_IDS.values()][:FOLLOWS]
    for sid, pid in follows:
        made = c.call(
            "POST",
            "/api/subscriptions",
            {"strategy_id": sid, "portfolio_id": pid, "mode": "notify"},
        )
        assert made.status == 201, made.text()

    listed = c.call("GET", "/api/subscriptions").json()
    rows = listed if isinstance(listed, list) else listed["items"]
    assert len(rows) == FOLLOWS, len(rows)

    for path in ("/api/auth/me", "/api/subscriptions"):
        c.call("GET", path)  # warm
        samples = []
        for _ in range(CALLS):
            took, resp = c.timed("GET", path)
            assert resp.status == 200, resp.text()
            samples.append(took)
        assert p95(samples) <= READ_BUDGET_S, f"{path} p95 {p95(samples):.3f}s"
