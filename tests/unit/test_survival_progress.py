"""The survival suite reports live progress (docs/design/live-progress.md,
section 4.1): one "Robustness tests" step, one weighted child per test in
the order they run, and named units inside the heavy tests."""

from __future__ import annotations

from stonks.core.progress import ProgressTracker, current, tracking
from stonks.core.protocols import SurvivalReport
from stonks.lab.survival.base import SurvivalSuite, progress_label, progress_weight
from stonks.lab.survival.permutation import permuted_scores
from stonks.lab.survival.registry import survival_test_classes


class _Fake:
    def __init__(self, test_id: str, *, publishes: bool = False, weight: float | None = None):
        self.id = test_id
        self.publishes_to_dataset = publishes
        if weight is not None:
            self.progress_weight = weight

    def run(self, strategy, context):
        current().detail(f"inside {self.id}")
        return SurvivalReport(test_id=self.id, passed=True, metrics={})


class _Scorer:
    def score_permutation(self, seed: int) -> float:
        return float(seed % 7)


def _node(doc: dict, *keys: str) -> dict:
    node = doc["root"]
    for key in keys:
        node = next(c for c in node["children"] if c["key"] == key)
    return node


def test_suite_plans_one_weighted_step_per_test_in_run_order():
    tracker = ProgressTracker()
    tracker.start()
    suite = SurvivalSuite([_Fake("oos"), _Fake("walk_forward", publishes=True, weight=4)])
    with tracking(tracker):
        reports = suite.run(object(), object())
    assert [r.test_id for r in reports] == ["oos", "walk_forward"]
    survival = _node(tracker.snapshot(), "survival")
    assert survival["label"] == "Robustness tests"
    assert survival["status"] == "done"
    children = survival["children"]
    assert [c["key"] for c in children] == ["walk_forward", "oos"]  # run order
    assert [c["weight"] for c in children] == [4, 1]
    assert children[0]["label"] == "Walk-forward test"
    assert children[1]["detail"] == "inside oos"
    assert all(c["status"] == "done" for c in children)


def test_heavy_tests_weigh_more():
    classes = survival_test_classes()
    for test_id in ("mcpt", "walk_forward", "walk_forward_mcpt", "cpcv", "mc_trades"):
        assert progress_weight(classes[test_id]) == 4
    for test_id in ("stress", "vs_random", "perturbation"):
        assert progress_weight(classes[test_id]) == 2
    assert progress_weight(classes["oos"]) == 1


def test_every_registered_test_has_a_plain_label():
    for test_id, cls in survival_test_classes().items():
        label = progress_label(cls)
        assert label and "_" not in label, test_id


def test_permutations_are_counted_by_name():
    tracker = ProgressTracker()
    tracker.start()
    with tracking(tracker):
        scores = permuted_scores(_Scorer(), 5, seed=3, max_workers=1)
    assert len(scores) == 5
    node = _node(tracker.snapshot(), "permutations")
    assert (node["label"], node["unit"], node["total"], node["done"]) == (
        "Permutations",
        "permutation",
        5,
        5,
    )
