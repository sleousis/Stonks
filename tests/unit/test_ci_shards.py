"""The CI test shard split in ``tools/ci_shards.py``."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tools import ci_shards

ROOT = Path(__file__).resolve().parents[2]


def _tree(tmp_path: Path, files: dict[str, int]) -> Path:
    for name, size in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x" * size)
    return tmp_path


def test_finds_test_modules_by_pytest_names_only(tmp_path):
    root = _tree(
        tmp_path,
        {
            "tests/unit/test_a.py": 1,
            "tests/unit/b_test.py": 1,
            "tests/unit/test_drift_test.py": 1,
            "tests/conftest.py": 1,
            "tests/helpers.py": 1,
            "tests/fixtures/data.json": 1,
        },
    )
    assert ci_shards.find_test_files(root / "tests", root) == [
        "tests/unit/b_test.py",
        "tests/unit/test_a.py",
        "tests/unit/test_drift_test.py",
    ]


def test_every_file_lands_in_exactly_one_shard(tmp_path):
    files = {f"tests/test_{i:02d}.py": (i * 37) % 101 + 1 for i in range(40)}
    root = _tree(tmp_path, files)
    shards = [ci_shards.shard(root / "tests", root, k, 4) for k in range(1, 5)]
    flat = [f for s in shards for f in s]
    assert sorted(flat) == sorted(files)
    assert len(flat) == len(set(flat))
    assert all(shards)


def test_split_is_deterministic_and_balanced_by_size(tmp_path):
    files = {"tests/test_big.py": 900, "tests/test_mid.py": 500, "tests/test_s1.py": 300}
    files |= {f"tests/test_t{i}.py": 100 for i in range(4)}
    root = _tree(tmp_path, files)
    first = [ci_shards.shard(root / "tests", root, k, 2) for k in (1, 2)]
    again = [ci_shards.shard(root / "tests", root, k, 2) for k in (1, 2)]
    assert first == again
    sizes = [sum(files[f] for f in s) for s in first]
    assert max(sizes) - min(sizes) <= 100


@pytest.mark.parametrize(("index", "total"), [(0, 4), (5, 4), (1, 0)])
def test_rejects_a_shard_outside_the_range(tmp_path, index, total):
    root = _tree(tmp_path, {"tests/test_a.py": 1})
    with pytest.raises(ValueError):
        ci_shards.shard(root / "tests", root, index, total)


WORKFLOWS = ROOT / ".github" / "workflows"

#: (workflow file, sharded job, shard count variable, the job that reads it)
SHARDED_JOBS = [
    ("ci.yml", "test-shard", "CI_SHARDS"),
    ("python-3-12.yml", "test-python-3-12", "CI_SHARDS"),
    ("e2e.yml", "e2e-shard", "E2E_SHARDS"),
]


def _shard_count(workflow: str, job: str, var: str) -> tuple[int, list[int] | str]:
    data = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))
    spec = data["jobs"][job]
    env = {**data.get("env", {}), **spec.get("env", {})}
    return int(env[var]), spec["strategy"]["matrix"]["shard"]


@pytest.mark.parametrize(("workflow", "job", "var"), SHARDED_JOBS)
def test_each_workflow_matrix_matches_its_shard_count(workflow, job, var):
    """A matrix shorter than the count would silently skip test modules."""
    count, matrix = _shard_count(workflow, job, var)
    if workflow not in ("ci.yml", "e2e.yml"):
        assert matrix == list(range(1, count + 1))
        return
    # In CI and E2E the changes job picks the shards: every one of the count
    # for the whole suite, fewer for a pull request's selection.
    assert matrix == "${{ fromJSON(needs.changes.outputs.shards) }}"
    jobs = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))["jobs"]
    script = "\n".join(step.get("run", "") for step in jobs["changes"]["steps"])
    assert f'--max-shards "${var}"' in script
    assert f'seq -s, 1 "${var}"' in script


def test_python_3_12_uses_the_ci_split():
    assert (
        _shard_count("python-3-12.yml", "test-python-3-12", "CI_SHARDS")[0]
        == (_shard_count("ci.yml", "test-shard", "CI_SHARDS")[0])
    )


@pytest.mark.parametrize(
    ("folder", "workflow", "job", "var"),
    [
        ("tests", "ci.yml", "test-shard", "CI_SHARDS"),
        ("tests/e2e", "e2e.yml", "e2e-shard", "E2E_SHARDS"),
    ],
)
def test_the_committed_durations_balance_the_ci_shards(folder, workflow, job, var):
    """The slowest shard sets the wall time; it stays within 10% of the mean."""
    count, _ = _shard_count(workflow, job, var)
    tests = ROOT / folder
    durations = ci_shards.load_durations(ROOT)
    cost = ci_shards.weights(ci_shards.find_test_files(tests, ROOT), ROOT, durations, tests=tests)
    loads = [
        sum(cost[f] for f in ci_shards.shard(tests, ROOT, k, count, durations))
        for k in range(1, count + 1)
    ]
    assert max(loads) <= 1.1 * (sum(loads) / count)


def test_the_repo_suite_splits_into_the_ci_shards():
    shards = [ci_shards.shard(ROOT / "tests", ROOT, k, 4) for k in range(1, 5)]
    flat = [f for s in shards for f in s]
    assert sorted(flat) == ci_shards.find_test_files(ROOT / "tests", ROOT)
    assert "tests/unit/test_ci_shards.py" in flat
    assert all(shards)


def test_main_prints_one_path_per_line(tmp_path, capsys, monkeypatch):
    root = _tree(tmp_path, {"tests/test_a.py": 5, "tests/test_b.py": 3})
    monkeypatch.chdir(root)
    assert ci_shards.main(["1", "1"]) == 0
    assert capsys.readouterr().out.split() == ["tests/test_a.py", "tests/test_b.py"]


def test_main_rejects_bad_arguments(capsys):
    assert ci_shards.main(["x"]) == 2
    assert "usage" in capsys.readouterr().err


def test_main_splits_a_named_folder_only(tmp_path, capsys, monkeypatch):
    root = _tree(
        tmp_path,
        {"tests/unit/test_u.py": 9, "tests/e2e/test_a.py": 5, "tests/e2e/test_b.py": 3},
    )
    monkeypatch.chdir(root)
    assert ci_shards.main(["1", "1", "tests/e2e"]) == 0
    assert capsys.readouterr().out.split() == ["tests/e2e/test_a.py", "tests/e2e/test_b.py"]


def test_main_rejects_a_missing_folder(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert ci_shards.main(["1", "4", "tests/nowhere"]) == 2
    assert "usage" in capsys.readouterr().err


def test_the_e2e_journeys_split_into_four_shards():
    """The E2E workflow's matrix: every journey file in one shard, none empty."""
    tests = ROOT / "tests" / "e2e"
    shards = [ci_shards.shard(tests, ROOT, k, 4) for k in range(1, 5)]
    flat = [f for s in shards for f in s]
    assert sorted(flat) == ci_shards.find_test_files(tests, ROOT)
    assert len(flat) == len(set(flat))
    assert all(shards)


# ---- Balancing by measured time (tools/test_durations.json) -----------------


def test_measured_seconds_beat_file_size(tmp_path):
    """A small slow file counts by its seconds, not its bytes."""
    files = {"tests/test_slow.py": 10, "tests/test_big.py": 1000, "tests/test_mid.py": 900}
    root = _tree(tmp_path, files)
    durations = {"tests/test_slow.py": 100.0, "tests/test_big.py": 50.0, "tests/test_mid.py": 50.0}
    shards = [ci_shards.shard(root / "tests", root, k, 2, durations) for k in (1, 2)]
    assert ["tests/test_slow.py"] in shards
    assert ["tests/test_big.py", "tests/test_mid.py"] in shards


def test_longest_first_balances_seconds(tmp_path):
    secs = {f"tests/test_{i:02d}.py": float((i * 13) % 29 + 1) for i in range(30)}
    root = _tree(tmp_path, dict.fromkeys(secs, 10))
    shards = [ci_shards.shard(root / "tests", root, k, 3, secs) for k in (1, 2, 3)]
    loads = [sum(secs[f] for f in s) for s in shards]
    assert max(loads) - min(loads) <= max(secs.values())
    flat = [f for s in shards for f in s]
    assert sorted(flat) == sorted(secs)
    assert len(flat) == len(set(flat))


def test_unknown_files_use_size_times_median_seconds_per_byte(tmp_path):
    files = {"tests/test_a.py": 100, "tests/test_b.py": 200, "tests/test_c.py": 300}
    files |= {"tests/test_new.py": 1000}
    root = _tree(tmp_path, files)
    # seconds per byte: 0.01, 0.02, 0.5 -> median 0.02, so test_new is 20 s.
    durations = {"tests/test_a.py": 1.0, "tests/test_b.py": 4.0, "tests/test_c.py": 150.0}
    weights = ci_shards.weights(ci_shards.find_test_files(root / "tests", root), root, durations)
    assert weights["tests/test_new.py"] == pytest.approx(20.0)
    assert weights["tests/test_c.py"] == 150.0


def test_without_any_durations_size_is_the_weight(tmp_path):
    root = _tree(tmp_path, {"tests/test_a.py": 7, "tests/test_b.py": 3})
    names = ci_shards.find_test_files(root / "tests", root)
    assert ci_shards.weights(names, root, {}) == {"tests/test_a.py": 7.0, "tests/test_b.py": 3.0}


def test_durations_for_deleted_files_are_ignored(tmp_path):
    root = _tree(tmp_path, {"tests/test_a.py": 10, "tests/test_b.py": 10})
    durations = {"tests/test_a.py": 5.0, "tests/test_gone.py": 500.0}
    shards = [ci_shards.shard(root / "tests", root, k, 2, durations) for k in (1, 2)]
    assert sorted(f for s in shards for f in s) == ["tests/test_a.py", "tests/test_b.py"]


def test_e2e_journeys_weigh_nothing_in_the_whole_suite_split(tmp_path):
    """The Python shards only collect and skip the opt-in browser journeys."""
    root = _tree(
        tmp_path,
        {"tests/unit/test_u.py": 10, "tests/e2e/test_j.py": 10},
    )
    durations = {"tests/unit/test_u.py": 5.0, "tests/e2e/test_j.py": 300.0}
    names = ci_shards.find_test_files(root / "tests", root)
    assert ci_shards.weights(names, root, durations)["tests/e2e/test_j.py"] == 0.0
    e2e = ci_shards.find_test_files(root / "tests" / "e2e", root)
    assert ci_shards.weights(e2e, root, durations, tests=root / "tests" / "e2e") == {
        "tests/e2e/test_j.py": 300.0
    }


def test_shard_reads_the_durations_file_under_root(tmp_path):
    root = _tree(tmp_path, {"tests/test_slow.py": 1, "tests/test_a.py": 50, "tests/test_b.py": 50})
    (root / "tools").mkdir()
    (root / "tools" / "test_durations.json").write_text(
        '{"tests/test_slow.py": 90.0, "tests/test_a.py": 40.0, "tests/test_b.py": 40.0}'
    )
    assert ci_shards.shard(root / "tests", root, 1, 2) == ["tests/test_slow.py"]


def test_the_committed_durations_file_is_valid():
    data = ci_shards.load_durations(ROOT)
    assert data, "tools/test_durations.json is missing or empty"
    assert all(k.startswith("tests/") and k.endswith(".py") for k in data)
    assert all(isinstance(v, float | int) and v >= 0 for v in data.values())
    assert list(data) == sorted(data)


# ---- A pull request's selection (tools/affected_tests.py) -------------------


def test_only_splits_the_selected_modules(tmp_path):
    files = {f"tests/test_{i}.py": 10 * (i + 1) for i in range(6)}
    root = _tree(tmp_path, files)
    only = {"tests/test_1.py", "tests/test_4.py", "tests/test_5.py"}
    shards = [ci_shards.shard(root / "tests", root, k, 2, {}, only=only) for k in (1, 2)]
    flat = [f for s in shards for f in s]
    assert sorted(flat) == sorted(only)
    assert ["tests/test_5.py"] in shards


def test_main_reads_the_selection_from_a_file(tmp_path, capsys, monkeypatch):
    root = _tree(tmp_path, {"tests/test_a.py": 5, "tests/test_b.py": 3, "tests/test_c.py": 4})
    (root / "selected.json").write_text('["tests/test_b.py", "tests/test_c.py"]')
    monkeypatch.chdir(root)
    assert ci_shards.main(["1", "1", "--only", "selected.json"]) == 0
    assert capsys.readouterr().out.split() == ["tests/test_b.py", "tests/test_c.py"]
