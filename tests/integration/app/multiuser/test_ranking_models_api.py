"""Trained ranking models over the API (REQ-LEAD-RANK-18): train one at
several cutoffs, use it in a ranking system, and see that a past date is
scored only by a model from before it."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from stonks.factors.ranking_model import usable_from
from tests.integration.app.test_factors_service import TICKERS, seed_factor_lake

BASE = "/api/factors/ranking-models"
RECIPE = {
    "factors": "ROC5, STD20",
    "universe": TICKERS,
    "first_cutoff": "2025-10-31",
    "last_cutoff": "2025-12-31",
    "every_months": 2,
    "train_years": 1,
    "horizon_bars": 5,
    "max_iter": 10,
    "min_samples_leaf": 5,
}


@pytest.fixture
def lake(settings, seeded):
    seed_factor_lake(settings.lake.path)


def _train(client, headers, model_id: str, **body) -> dict:
    job = client.post(f"{BASE}/{model_id}/train", json=body, headers=headers)
    assert job.status_code == 202, job.text
    done = client.app.state.services.runner.wait(job.json()["id"], timeout=120)
    assert done.status == "succeeded", done.error
    return client.get(f"{BASE}/{model_id}", headers=headers).json()


def test_a_trained_model_is_a_factor_that_never_sees_the_future(client, people, lake, settings):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    made = client.post(BASE, json={"name": "Learned", "recipe": RECIPE}, headers=alice)
    assert made.status_code == 201, made.text
    mid = made.json()["id"]
    assert mid.startswith("rkm_") and made.json()["untrained"] == 2
    assert client.get(f"{BASE}/{mid}", headers=bob).status_code == 404

    model = _train(client, alice, mid)
    assert [(v["data_end"], v["status"]) for v in model["versions"]] == [
        ("2025-10-31", "ready"),
        ("2025-12-31", "ready"),
    ]
    first = usable_from(date(2025, 10, 31), 6)
    assert model["versions"][0]["usable_from"] == first.isoformat()
    folder = Path(settings.registry.artifacts_dir) / "ranking_models" / mid
    kept = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    spec = {"root": {"children": [{"factor": mid, "weight": 2}, {"factor": "ROC20"}]}}
    system = client.post(
        "/api/factors/rankings", json={"name": "With a model", "spec": spec}, headers=alice
    )
    assert system.status_code == 201, system.text
    rid = system.json()["id"]
    stolen = client.post("/api/factors/rankings", json={"name": "x", "spec": spec}, headers=bob)
    assert stolen.status_code == 422, stolen.text

    def scores(day: str) -> list[dict]:
        body = {"universe": TICKERS, "as_of": day}
        res = client.post(f"/api/factors/rankings/{rid}/scores", json=body, headers=alice)
        assert res.status_code == 200, res.text
        return res.json()["names"]

    # before the first version may score, the model is a missing factor
    assert {n["missing_factors"] for n in scores("2025-11-03")} == {1}
    early = scores("2025-12-15")
    assert {n["missing_factors"] for n in early} == {0}

    # a later version is added, and nothing about the past moves
    grown = _train(client, alice, mid, through="2026-02-28")
    assert len(grown["versions"]) == 3
    assert {p: p.read_bytes() for p in kept} == kept
    assert scores("2025-12-15") == early

    # in use, then deleted with its files
    assert client.delete(f"{BASE}/{mid}", headers=alice).status_code == 409
    client.delete(f"/api/factors/rankings/{rid}", headers=alice)
    assert client.delete(f"{BASE}/{mid}", headers=alice).status_code == 204
    assert not folder.exists()


def test_too_little_data_is_a_failed_version_in_words(client, people, lake):
    alice = people["alice"]["headers"]
    recipe = RECIPE | {"first_cutoff": "2025-06-10", "last_cutoff": "2025-06-10"}
    made = client.post(BASE, json={"name": "Early", "recipe": recipe}, headers=alice).json()
    model = _train(client, alice, made["id"])
    assert model["versions"][0]["status"] == "failed" and model["versions"][0]["error"]
    assert model["untrained"] == 1


def test_a_changed_model_file_is_never_used(client, people, lake, settings):
    alice = people["alice"]["headers"]
    recipe = RECIPE | {"last_cutoff": "2025-10-31"}
    mid = client.post(BASE, json={"name": "M", "recipe": recipe}, headers=alice).json()["id"]
    _train(client, alice, mid)
    folder = Path(settings.registry.artifacts_dir) / "ranking_models" / mid / "2025-10-31"
    (folder / "params.json").write_text("{}", encoding="utf-8")
    spec = {"root": {"children": [{"factor": mid}]}}
    rid = client.post(
        "/api/factors/rankings", json={"name": "S", "spec": spec}, headers=alice
    ).json()["id"]
    res = client.post(
        f"/api/factors/rankings/{rid}/scores",
        json={"universe": TICKERS, "as_of": "2025-12-15"},
        headers=alice,
    )
    assert res.status_code == 422 and "changed since" in res.text


@pytest.mark.parametrize(
    "change",
    [
        {"universe_id": "fac"},
        {"first_cutoff": "2026-02-01"},
        {"first_cutoff": "1950-01-31", "every_months": 1},
        {"factors": "nope("},
        {"last_cutoff": "2999-01-01", "every_months": 60},
    ],
)
def test_a_bad_recipe_is_refused(client, people, lake, change):
    body = {"name": "Bad", "recipe": RECIPE | change}
    assert client.post(BASE, json=body, headers=people["alice"]["headers"]).status_code == 422


def test_a_model_deleted_while_it_trains_leaves_no_files(
    client, people, lake, settings, monkeypatch
):
    from stonks.strategies.examples.learning_ranker import LearningRanker

    alice = people["alice"]["headers"]
    recipe = RECIPE | {"last_cutoff": "2025-10-31"}
    mid = client.post(BASE, json={"name": "Gone", "recipe": recipe}, headers=alice).json()["id"]
    save = LearningRanker.save

    def delete_then_save(self, path):
        assert client.delete(f"{BASE}/{mid}", headers=alice).status_code == 204
        return save(self, path)

    monkeypatch.setattr(LearningRanker, "save", delete_then_save)
    job = client.post(f"{BASE}/{mid}/train", json={}, headers=alice).json()
    done = client.app.state.services.runner.wait(job["id"], timeout=120)
    assert done.status == "failed"
    assert not (Path(settings.registry.artifacts_dir) / "ranking_models" / mid).exists()


def test_two_trainings_at_once_keep_the_first_ones_files(
    client, people, lake, settings, monkeypatch
):
    """The slower training of the same cutoff finds the version ready. Its
    own files must not replace the ones the stored digest names."""
    from stonks.strategies.examples.learning_ranker import LearningRanker

    alice = people["alice"]["headers"]
    recipe = RECIPE | {"last_cutoff": "2025-10-31"}
    made = client.post(BASE, json={"name": "Twice", "recipe": recipe}, headers=alice).json()
    folder = Path(settings.registry.artifacts_dir) / "ranking_models" / made["id"]
    save = LearningRanker.save
    kept: dict[Path, bytes] = {}

    def slow_save(self, path):
        monkeypatch.setattr(LearningRanker, "save", save)
        # the other training finishes first
        service = client.app.state.services.ranking_models
        service._train(people["alice"]["id"], made["id"])
        kept.update({p: p.read_bytes() for p in folder.rglob("*") if p.is_file()})
        save(self, path)
        (Path(path) / "params.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(LearningRanker, "save", slow_save)
    model = _train(client, alice, made["id"])
    assert [v["status"] for v in model["versions"]] == ["ready"]
    assert kept and {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == kept
