"""Two strangers and every route of the universes, screener, factors,
calendars, jobs and CSV import area (REQ-UNIV-OPEN-5).

Alice owns one of everything: a private universe, a saved screen with an
alert and an event, a portfolio with a CSV import, finished jobs and a
waiting one, a factor tear sheet. Bob signed up yesterday. Each route is
called as Bob with Alice's ids, and no answer may name what is hers. A new
route in the area fails the last test until it has a case here, so this
list cannot fall behind.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_statement_imports_api import _body as csv_body

AREA = (
    "/api/universes",
    "/api/screener",
    "/api/factors",
    "/api/calendars",
    "/api/jobs",
    "/api/statement-imports",
)
WINDOW = {"start": "2026-01-05", "end": "2026-03-31"}
#: Text only Alice wrote. It must never reach Bob.
SECRET = "ALICESECRET"
#: A saved CSV column mapping.
MAPPING = {
    "name": "Mine too",
    "headers": ["When", "What", "Amount"],
    "mapping": {"date": "When", "type": "What", "amount": "Amount"},
}
#: A one-factor ranking system tree.
RANKING = {"root": {"children": [{"factor": "$close"}]}}
RECIPE = {
    "factors": "ROC5",
    "universe": ["UP.US", "DOWN.US"],
    "first_cutoff": "2025-10-31",
    "last_cutoff": "2025-12-31",
}


@dataclass(frozen=True)
class Case:
    """``status``: what Bob must get (``None``: any answer without her data)."""

    method: str
    path: str
    body: Any = None
    params: dict[str, str] = field(default_factory=dict)
    status: int | None = None


def _get(path: str, status: int | None = None, **params: str) -> Case:
    return Case("GET", path, params=params, status=status)


#: One case per operation. ``{name}`` takes Alice's id.
CASES: dict[str, Case] = {
    # universes
    "listUniverses": _get("/api/universes", 200),
    "createUniverse": Case(
        "POST",
        "/api/universes",
        {
            "id": "bob_copy",
            "kind": "rule",
            "spec": {"universe_id": "{universe}", "start": "2026-01-05"},
        },
        status=404,
    ),
    "importIndexHistory": Case(
        "POST", "/api/universes/index-history", {"index_id": "toy", "content": "nope"}, status=422
    ),
    "deleteIndexHistoryDay": Case(
        "DELETE",
        "/api/universes/index-history/toy/2026-01-05",
        params={"reason": "x y"},
        status=403,
    ),
    "listUniverseExchanges": _get("/api/universes/exchanges", 200),
    "getUniverseRefreshResult": _get("/api/universes/refresh/{refresh}/result", 404),
    "getUniverseEnsureResult": _get("/api/universes/ensure/{ensure}/result", 404),
    "getUniverse": _get("/api/universes/{universe}", 404),
    "shareUniverse": Case("PUT", "/api/universes/{universe}/sharing", {"shared": True}, status=404),
    "updateUniverse": Case(
        "PUT",
        "/api/universes/{universe}",
        {"kind": "list", "spec": {"tickers": ["DOWN.US"]}},
        status=404,
    ),
    "deleteUniverse": Case("DELETE", "/api/universes/{universe}", status=403),
    "getUniverseMembers": _get("/api/universes/{universe}/members", 404),
    "getUniverseHistory": _get("/api/universes/{universe}/history", 404),
    "getUniverseCoverage": _get("/api/universes/{universe}/coverage", 404),
    "refreshUniverse": Case("POST", "/api/universes/{universe}/refresh", status=404),
    "ensureUniverseData": Case("POST", "/api/universes/{universe}/ensure", WINDOW, status=404),
    # screener
    "listScreenMetrics": _get("/api/screener/metrics", 200),
    "listScreenPresets": _get("/api/screener/presets", 200),
    "runScreen": Case("POST", "/api/screener/run", {"screen_id": "{screen}"}, status=404),
    "sizeScreen": Case("POST", "/api/screener/size", {"screen_id": "{screen}"}, status=404),
    # reads the market for a spec in the request, never a saved screen
    "getScreenMetricRanges": Case(
        "POST", "/api/screener/ranges", {"spec": {}, "metrics": ["return_1m"]}, status=200
    ),
    "submitScreenJob": Case("POST", "/api/screener/jobs", {"screen_id": "{screen}"}, status=404),
    "getScreenJobResult": _get("/api/screener/jobs/{screen_job}/result", 404),
    "listScreens": _get("/api/screener/screens", 200),
    "createScreen": Case(
        "POST", "/api/screener/screens", {"name": "Mine too", "spec": {}}, status=201
    ),
    "getScreen": _get("/api/screener/screens/{screen}", 404),
    "updateScreen": Case("PATCH", "/api/screener/screens/{screen}", {"name": "x"}, status=404),
    "deleteScreen": Case("DELETE", "/api/screener/screens/{screen}", status=404),
    "restoreScreen": Case("POST", "/api/screener/screens/{screen}/restore", status=404),
    "saveScreenAsUniverse": Case(
        "POST",
        "/api/screener/universes",
        {"universe_id": "bob_copy", "screen_id": "{screen}"},
        status=404,
    ),
    "listScreenAlerts": _get("/api/screener/alerts", 200),
    "listScreenAlertEvents": _get("/api/screener/alerts/events", 200, screen_id="{screen}"),
    "evaluateScreenAlerts": Case("POST", "/api/screener/alerts/evaluate", status=403),
    "getScreenAlertRunResult": _get("/api/screener/alerts/runs/{screen_job}/result", 403),
    "getScreenAlert": _get("/api/screener/screens/{screen}/alert", 404),
    "setScreenAlert": Case(
        "PUT", "/api/screener/screens/{screen}/alert", {"cadence": "daily"}, status=404
    ),
    "deleteScreenAlert": Case("DELETE", "/api/screener/screens/{screen}/alert", status=404),
    "restoreScreenAlert": Case("POST", "/api/screener/screens/{screen}/alert/restore", status=404),
    # factors
    "listFactors": _get("/api/factors", 200),
    "getFactor": _get("/api/factors/KMID", 200),
    "checkFactorExpression": Case(
        "POST", "/api/factors/check", {"expression": "$close"}, status=200
    ),
    "getFactorValues": Case(
        "POST",
        "/api/factors/values",
        {"factor": "KMID", "universe_id": "{universe}", "as_of": "2026-03-31"},
        status=404,
    ),
    "getFactorValueSources": Case(
        "POST",
        "/api/factors/sources",
        {"factor": "KMID", "ticker": "UP.US", "as_of": "2026-03-31"},
        status=200,
    ),
    "startFactorValues": Case(
        "POST",
        "/api/factors/values/jobs",
        {"factor": "KMID", "universe_id": "{universe}", "as_of": "2026-03-31"},
        status=404,
    ),
    "getFactorValuesResult": _get("/api/factors/values/jobs/{values_job}/result", 404),
    "startFactorTearsheet": Case(
        "POST",
        "/api/factors/tearsheets",
        {"factor": "KMID", "universe_id": "{universe}", **WINDOW},
        status=404,
    ),
    "getFactorTearsheetResult": _get("/api/factors/tearsheets/{tearsheet}/result", 404),
    "startFactorBench": Case(
        "POST",
        "/api/factors/bench",
        {"factors": "KMID", "universe_id": "{universe}", **WINDOW},
        status=404,
    ),
    "getFactorBenchResult": _get("/api/factors/bench/{factor_bench}/result", 404),
    "startRankTest": Case(
        "POST",
        "/api/factors/rank-tests",
        {"factor": "{ranking}", "universe": ["UP.US"], **WINDOW},
        status=404,
    ),
    "getRankTestResult": _get("/api/factors/rank-tests/{rank_test}/result", 404),
    # trained ranking models (REQ-LEAD-RANK-18)
    "listRankingModels": _get("/api/factors/ranking-models", 200),
    "createRankingModel": Case(
        "POST", "/api/factors/ranking-models", {"name": "Mine too", "recipe": RECIPE}, status=201
    ),
    "getRankingModel": _get("/api/factors/ranking-models/{ranking_model}", 404),
    "trainRankingModel": Case(
        "POST", "/api/factors/ranking-models/{ranking_model}/train", {}, status=404
    ),
    "deleteRankingModel": Case("DELETE", "/api/factors/ranking-models/{ranking_model}", status=404),
    # ranking systems (REQ-LEAD-RANK-1)
    "listRankingSystems": _get("/api/factors/rankings", 200),
    "createRankingSystem": Case(
        "POST", "/api/factors/rankings", {"name": "Mine too", "spec": RANKING}, status=201
    ),
    "getRankingSystem": _get("/api/factors/rankings/{ranking}", 404),
    "updateRankingSystem": Case(
        "PATCH", "/api/factors/rankings/{ranking}", {"name": "x"}, status=404
    ),
    "deleteRankingSystem": Case("DELETE", "/api/factors/rankings/{ranking}", status=404),
    "getRankingScores": Case(
        "POST",
        "/api/factors/rankings/{ranking}/scores",
        {"universe": ["UP.US"], "as_of": "2026-03-31"},
        status=404,
    ),
    "getRankingVersions": _get("/api/factors/rankings/{ranking}/versions", 404),
    "startRankingScores": Case(
        "POST",
        "/api/factors/rankings/{ranking}/scores/jobs",
        {"universe": ["UP.US"], "as_of": "2026-03-31"},
        status=404,
    ),
    "getRankingScoresResult": _get(
        "/api/factors/rankings/{ranking}/scores/jobs/{ranking_scores}/result", 404
    ),
    "explainRankingScore": Case(
        "POST",
        "/api/factors/rankings/{ranking}/explain",
        {"ticker": "UP.US", "universe": ["UP.US"], "as_of": "2026-03-31"},
        status=404,
    ),
    "startRankingExplain": Case(
        "POST",
        "/api/factors/rankings/{ranking}/explain/jobs",
        {"ticker": "UP.US", "universe": ["UP.US"], "as_of": "2026-03-31"},
        status=404,
    ),
    "getRankingExplainResult": _get(
        "/api/factors/rankings/{ranking}/explain/jobs/{ranking_explain}/result", 404
    ),
    # calendars
    "getCalendar": _get("/api/calendars", 404, scope="holdings", portfolio_id="{portfolio}"),
    "getNews": _get("/api/calendars/news", 404, scope="holdings", portfolio_id="{portfolio}"),
    "listEventAlertKinds": _get("/api/calendars/alert-kinds", 200),
    "getEarningsWarnings": _get("/api/calendars/earnings-warnings", 200, tickers="UP.US"),
    "getCalendarFeed": _get("/api/calendars/feed"),
    "createCalendarFeed": Case("POST", "/api/calendars/feed"),
    "revokeCalendarFeed": Case("DELETE", "/api/calendars/feed"),
    "listCalendarPush": _get("/api/calendars/push"),
    "disconnectCalendarPush": Case("DELETE", "/api/calendars/push"),
    "listPushCalendars": _get("/api/calendars/push/calendars"),
    "chooseCalendarPush": Case("PUT", "/api/calendars/push/calendar", {"calendar_id": "x"}),
    "runCalendarPush": Case("POST", "/api/calendars/push/run"),
    "startCalendarPush": Case("POST", "/api/calendars/push/google/connect"),
    "refreshCalendars": Case("POST", "/api/calendars/refresh", {}, status=403),
    "getCalendarRefreshResult": _get("/api/calendars/refresh/{refresh}/result", 404),
    # jobs
    "listJobs": _get("/api/jobs", 200),
    "getJob": _get("/api/jobs/{refresh}", 404),
    "cancelJob": Case("POST", "/api/jobs/{refresh}/cancel", status=404),
    "streamJobEvents": _get("/api/jobs/{refresh}/events", 404),
    "createStreamToken": Case("POST", "/api/jobs/{refresh}/stream-token", status=404),
    # CSV imports
    "listStatementImports": _get("/api/statement-imports", 200),
    "listStatementPresets": _get("/api/statement-imports/presets", 200),
    "previewStatementImport": Case(
        "POST",
        "/api/statement-imports/preview",
        csv_body(portfolio_id="{portfolio}"),
        status=404,
    ),
    "commitStatementImport": Case(
        "POST", "/api/statement-imports", csv_body(portfolio_id="{portfolio}"), status=404
    ),
    "checkStatementImportUndo": _get("/api/statement-imports/{import}/undo-check", 404),
    "undoStatementImport": Case("POST", "/api/statement-imports/{import}/undo", status=404),
    "listStatementMappings": _get("/api/statement-imports/mappings", 200),
    "saveStatementMapping": Case("POST", "/api/statement-imports/mappings", MAPPING, status=201),
    "deleteStatementMapping": Case(
        "DELETE", "/api/statement-imports/mappings/{mapping}", status=404
    ),
    "mapStatementSymbol": Case(
        "POST",
        "/api/statement-imports/symbols",
        {"raw_symbol": "NOTICKER", "ticker": "UP.US"},
        status=404,
    ),
}


def _fill(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    if isinstance(value, str):
        for name, found in ids.items():
            value = value.replace("{" + name + "}", found)
    return value


def _call(client, headers, case: Case, ids: dict[str, str]):
    return client.request(
        case.method,
        _fill(case.path, ids),
        json=_fill(case.body, ids),
        params=_fill(case.params, ids),
        headers=headers,
    )


@pytest.fixture
def alice_ids(client, people, settings) -> dict[str, str]:
    """One of everything, made through the API as Alice."""
    headers = people["alice"]["headers"]
    runner = client.app.state.services.runner

    def post(path: str, body: Any = None, expect: int = 201) -> dict:
        resp = client.post(path, json=body, headers=headers)
        assert resp.status_code == expect, (path, resp.text)
        return resp.json()

    def done(path: str, body: Any = None) -> str:
        job = post(path, body, 202)
        runner.wait(job["id"], timeout=60)
        return job["id"]

    ids = {"universe": f"{SECRET.lower()}_u"}
    uid = ids["universe"]
    post(
        "/api/universes",
        {
            "id": uid,
            "kind": "list",
            "name": f"{SECRET} universe",
            "description": f"{SECRET} idea",
            "spec": {"tickers": ["UP.US"]},
        },
    )
    ids["refresh"] = done(f"/api/universes/{uid}/refresh")
    ids["ensure"] = done(f"/api/universes/{uid}/ensure", WINDOW)
    ids["tearsheet"] = done(
        "/api/factors/tearsheets", {"factor": "KMID", "universe_id": uid, **WINDOW}
    )
    ids["values_job"] = done(
        "/api/factors/values/jobs", {"factor": "KMID", "universe_id": uid, "as_of": "2026-03-31"}
    )
    ids["screen"] = post(
        "/api/screener/screens", {"name": f"{SECRET} screen", "spec": {"universe_id": uid}}
    )["id"]
    ids["screen_job"] = done("/api/screener/jobs", {"screen_id": ids["screen"]})
    ids["ranking"] = post("/api/factors/rankings", {"name": f"{SECRET} ranking", "spec": RANKING})[
        "id"
    ]
    ids["ranking_scores"] = done(
        f"/api/factors/rankings/{ids['ranking']}/scores/jobs",
        {"universe": ["UP.US"], "as_of": "2026-03-31"},
    )
    ids["ranking_explain"] = done(
        f"/api/factors/rankings/{ids['ranking']}/explain/jobs",
        {"ticker": "UP.US", "universe": ["UP.US"], "as_of": "2026-03-31"},
    )
    ids["factor_bench"] = done(
        "/api/factors/bench", {"factors": "KMID", "universe_id": uid, **WINDOW}
    )
    ids["rank_test"] = done(
        "/api/factors/rank-tests", {"factor": "KMID", "universe_id": uid, **WINDOW}
    )
    ids["ranking_model"] = post(
        "/api/factors/ranking-models", {"name": f"{SECRET} model", "recipe": RECIPE}
    )["id"]
    on = client.put(
        f"/api/screener/screens/{ids['screen']}/alert", json={"cadence": "daily"}, headers=headers
    )
    assert on.status_code == 200, on.text
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO screen_alert_events (screen_id, owner_id, as_of, tickers_json, matched,"
            " created_at) VALUES (?, ?, '2026-03-31', '[\"UP.US\"]', 1, '2026-03-31T00:00:00')",
            [ids["screen"], people["alice"]["id"]],
        )
    made = post("/api/statement-imports", csv_body(new_portfolio=f"{SECRET} broker"), 201)
    ids["import"], ids["portfolio"] = str(made["id"]), made["portfolio_id"]
    ids["mapping"] = post(
        "/api/statement-imports/mappings", {**MAPPING, "name": f"{SECRET} mapping"}
    )["id"]
    # One imported row nobody found a ticker for, so there is one to map by hand.
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE broker_activities SET ticker = NULL, raw_symbol = 'NOTICKER' WHERE id ="
            " (SELECT MIN(id) FROM broker_activities WHERE import_id = ? AND ticker IS NOT NULL)",
            [made["id"]],
        )
    return ids


def test_a_stranger_gets_nothing_of_hers_from_any_route(client, people, alice_ids):
    bob = people["bob"]["headers"]
    wrong: list[str] = []
    for operation, case in CASES.items():
        resp = _call(client, bob, case, alice_ids)
        sent = f"{_fill(case.path, alice_ids)} {_fill(case.body, alice_ids)} {case.params}"
        if case.status is not None and resp.status_code != case.status:
            wrong.append(f"{operation}: {resp.status_code} not {case.status}: {resp.text[:200]}")
        if resp.status_code >= 500 and resp.status_code != 503:
            wrong.append(f"{operation}: {resp.status_code}")
        if SECRET in resp.text:
            wrong.append(f"{operation} shows her text: {resp.text[:200]}")
        for name, found in alice_ids.items():
            # an error may repeat the id Bob sent himself
            echoed = found in sent or any(f"{{{name}}}" in v for v in case.params.values())
            if len(found) > 3 and found in resp.text and not echoed:
                wrong.append(f"{operation} shows her {name}")
    assert wrong == []


def test_she_still_sees_all_of_it(client, people, alice_ids):
    """The sweep proves something only when the data is there."""
    alice = people["alice"]["headers"]
    for operation in (
        "getUniverse",
        "getUniverseMembers",
        "getUniverseRefreshResult",
        "getUniverseEnsureResult",
        "getFactorTearsheetResult",
        "getFactorValuesResult",
        "getScreen",
        "getScreenAlert",
        "getScreenJobResult",
        "getJob",
        "getCalendar",
        "mapStatementSymbol",
        "checkStatementImportUndo",
    ):
        resp = _call(client, alice, CASES[operation], alice_ids)
        assert resp.status_code == 200, (operation, resp.text)
    for operation in (
        "listUniverses",
        "listScreens",
        "listScreenAlerts",
        "listStatementImports",
        "listStatementMappings",
    ):
        assert SECRET in _call(client, alice, CASES[operation], alice_ids).text, operation
    assert _call(client, alice, CASES["listScreenAlertEvents"], alice_ids).json()["total"] == 1


def test_an_admin_sees_jobs_and_universes_but_no_screens(client, people, alice_ids):
    ada = people["ada"]["headers"]
    assert _call(client, ada, CASES["getUniverse"], alice_ids).status_code == 200
    assert _call(client, ada, CASES["getJob"], alice_ids).status_code == 200
    for operation in (
        "getScreen",
        "getScreenAlert",
        "checkStatementImportUndo",
        "undoStatementImport",
        "deleteStatementMapping",
    ):
        assert _call(client, ada, CASES[operation], alice_ids).status_code == 404, operation
    for operation in (
        "listScreens",
        "listScreenAlerts",
        "listScreenAlertEvents",
        "listStatementMappings",
    ):
        assert SECRET not in _call(client, ada, CASES[operation], alice_ids).text, operation


def test_every_route_of_the_area_has_a_case(client):
    spec = client.app.openapi()
    routes = {
        operation["operationId"]
        for path, methods in spec["paths"].items()
        if path.startswith(tuple(f"{a}/" for a in AREA)) or path in AREA
        for method, operation in methods.items()
        if method in ("get", "post", "put", "patch", "delete")
    }
    assert routes == set(CASES)
