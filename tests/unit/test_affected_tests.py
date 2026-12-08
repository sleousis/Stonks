"""The pull request test selector in ``tools/affected_tests.py``."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tools import affected_tests as at

ROOT = Path(__file__).resolve().parents[2]


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


#: A small repo: a chain stonks.a <- stonks.b, one test per module, a few
#: more tests that touch nothing, so a selection stays under half the suite.
BASE = {
    "src/stonks/__init__.py": "",
    "src/stonks/a.py": "VALUE = 1\n",
    "src/stonks/b.py": "from stonks.a import VALUE\n",
    "src/stonks/pkg/__init__.py": "",
    "src/stonks/pkg/c.py": "from . import d\n",
    "src/stonks/pkg/d.py": "X = 2\n",
    "src/stonks/store/migrations_sqlite/001_init.sql": "create table t (x int);\n",
    "tests/__init__.py": "",
    "tests/conftest.py": "",
    "tests/unit/__init__.py": "",
    "tests/unit/test_a.py": "from stonks.a import VALUE\n",
    "tests/unit/test_b.py": "import stonks.b\n",
    "tests/unit/test_c.py": "from stonks.pkg import c\n",
    **{f"tests/unit/test_other{i}.py": "import os\n" for i in range(6)},
    "docs/guide.md": "# Guide\n",
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _tree(tmp_path, BASE)


def _select(root: Path, *changes: str | at.Change) -> at.Selection:
    parsed = [at.Change("M", c) if isinstance(c, str) else c for c in changes]
    return at.select(parsed, root, durations={})


def test_a_direct_import_selects_the_test_that_imports_it(repo):
    sel = _select(repo, "src/stonks/b.py")
    assert sel.mode == "some"
    assert sel.tests == ("tests/unit/test_b.py",)


def test_a_transitive_import_selects_every_test_above_it(repo):
    sel = _select(repo, "src/stonks/a.py")
    assert sel.mode == "some"
    assert sel.tests == ("tests/unit/test_a.py", "tests/unit/test_b.py")


def test_a_relative_import_counts(repo):
    sel = _select(repo, "src/stonks/pkg/d.py")
    assert sel.tests == ("tests/unit/test_c.py",)


def test_a_changed_test_module_runs_itself(repo):
    sel = _select(repo, "tests/unit/test_other3.py")
    assert sel.tests == ("tests/unit/test_other3.py",)


@pytest.mark.parametrize(
    "path",
    [
        "tests/conftest.py",
        "tests/integration/conftest.py",
        "src/stonks/store/migrations_sqlite/001_init.sql",
        "src/stonks/store/migrations_duckdb/010_new.sql",
        "pyproject.toml",
        "uv.lock",
        "config/default.toml",
        "tools/ci_shards.py",
        "tools/affected_tests.py",
        ".github/workflows/ci.yml",
        "tests/fixtures/eodhd/prices.json",
        "tests/fakes/broker.py",
    ],
)
def test_shared_inputs_run_everything(repo, path):
    sel = _select(repo, "src/stonks/b.py", path)
    assert sel.mode == "all"
    assert path in sel.reason


def test_a_migration_change_runs_everything(repo):
    sel = _select(repo, "src/stonks/store/migrations_sqlite/001_init.sql")
    assert sel.mode == "all"


def test_a_conftest_change_runs_everything(repo):
    sel = _select(repo, "tests/conftest.py")
    assert sel.mode == "all"


def test_a_rename_selects_tests_of_the_old_and_the_new_name(repo):
    # stonks/a.py became stonks/a2.py; test_a still imports the old name and
    # would now fail, test_new imports the new one.
    (repo / "src/stonks/a.py").rename(repo / "src/stonks/a2.py")
    (repo / "tests/unit/test_new.py").write_text("import stonks.a2\n", encoding="utf-8")
    sel = _select(
        repo,
        at.Change("R", "src/stonks/a2.py", "src/stonks/a.py"),
        at.Change("A", "tests/unit/test_new.py"),
    )
    assert sel.mode == "some"
    assert sel.tests == ("tests/unit/test_a.py", "tests/unit/test_b.py", "tests/unit/test_new.py")


def test_a_deleted_module_selects_the_tests_that_still_import_it(repo):
    (repo / "src/stonks/pkg/d.py").unlink()
    sel = _select(repo, at.Change("D", "src/stonks/pkg/d.py"))
    assert sel.tests == ("tests/unit/test_c.py",)


def test_a_deleted_test_module_runs_nothing(repo):
    (repo / "tests/unit/test_other1.py").unlink()
    sel = _select(repo, at.Change("D", "tests/unit/test_other1.py"))
    assert sel.mode == "none"


def test_docs_only_runs_nothing(repo):
    sel = _select(repo, "docs/guide.md", "README.md")
    assert sel.mode == "none"
    assert sel.tests == ()
    assert "docs" in sel.reason


def test_docs_that_tests_read_are_not_docs_only(repo):
    assert not at.docs_only("docs/api/rest.md")
    assert not at.docs_only("docs/site/index.md")
    assert not at.docs_only("src/stonks/assistant/skills/x.md")
    assert at.docs_only("docs/requirements/univ.md")
    assert at.docs_only("CONTRIBUTING.md")


def test_more_than_half_the_suite_runs_everything(repo):
    # test_a + test_b is 2 of 11 modules by size; make them most of the time.
    durations = {"tests/unit/test_a.py": 100.0, "tests/unit/test_b.py": 100.0}
    durations |= {f"tests/unit/test_other{i}.py": 1.0 for i in range(6)}
    durations |= {"tests/unit/test_c.py": 1.0}
    sel = at.select([at.Change("M", "src/stonks/a.py")], repo, durations=durations)
    assert sel.mode == "all"
    assert "half" in sel.reason


def test_a_string_module_path_is_an_import(repo):
    (repo / "src/stonks/cli.py").write_text('COMMANDS = {"b": "stonks.b:main"}\n')
    (repo / "tests/unit/test_cli.py").write_text("import stonks.cli\n")
    sel = _select(repo, "src/stonks/b.py")
    assert sel.tests == ("tests/unit/test_b.py", "tests/unit/test_cli.py")


def test_a_discovering_registry_depends_on_every_plugin_module(repo):
    _tree(
        repo,
        {
            "src/stonks/rules/__init__.py": (
                "import importlib, pkgutil\n"
                "def discover():\n"
                "    import stonks.rules as package\n"
                "    for info in pkgutil.iter_modules(package.__path__):\n"
                "        importlib.import_module(f'{package.__name__}.{info.name}')\n"
            ),
            "src/stonks/rules/cap.py": "LIMIT = 1\n",
            "tests/unit/test_rules.py": "from stonks.rules import discover\n",
        },
    )
    sel = _select(repo, "src/stonks/rules/cap.py")
    assert sel.tests == ("tests/unit/test_rules.py",)


def test_a_package_data_file_selects_the_package_users(repo):
    _tree(repo, {"src/stonks/pkg/prompt.txt": "hello\n"})
    sel = _select(repo, "src/stonks/pkg/prompt.txt")
    assert sel.tests == ("tests/unit/test_c.py",)


def test_a_file_named_in_a_test_selects_that_test(repo):
    _tree(
        repo,
        {
            "deploy/compose.yaml": "services: {}\n",
            "tests/unit/test_deploy.py": 'PATH = "deploy/compose.yaml"\n',
        },
    )
    sel = _select(repo, "deploy/compose.yaml")
    assert sel.tests == ("tests/unit/test_deploy.py",)


def test_an_unreferenced_non_python_file_runs_nothing(repo):
    _tree(repo, {"web/src/app/page.ts": "export {}\n"})
    sel = _select(repo, "web/src/app/page.ts")
    assert sel.mode == "none"


def test_e2e_journeys_are_left_to_the_e2e_workflow(repo):
    _tree(repo, {"tests/e2e/__init__.py": "", "tests/e2e/test_journey.py": "import stonks.b\n"})
    sel = _select(repo, "src/stonks/b.py")
    assert sel.tests == ("tests/unit/test_b.py",)


def test_parse_name_status_reads_git_output():
    text = "M\tsrc/a.py\nR087\told/b.py\tnew/b.py\nD\tgone.py\nA\tnew.py\n"
    assert at.parse_changes(text) == [
        at.Change("M", "src/a.py"),
        at.Change("R", "new/b.py", "old/b.py"),
        at.Change("D", "gone.py"),
        at.Change("A", "new.py"),
    ]


def test_parse_plain_paths():
    assert at.parse_changes("a.py\n\nb.md\n") == [at.Change("M", "a.py"), at.Change("M", "b.md")]


def test_shard_count_scales_with_the_selection():
    assert at.shard_count(0.0, total=1000.0, max_shards=4) == 1
    assert at.shard_count(100.0, total=1000.0, max_shards=4) == 1
    assert at.shard_count(300.0, total=1000.0, max_shards=4) == 2
    assert at.shard_count(1000.0, total=1000.0, max_shards=4) == 4


def test_the_graph_cache_is_reused_and_refreshed(repo):
    cache = repo / ".cache.json"
    first = at.build_graph(repo, cache=cache)
    assert cache.is_file()
    (repo / "src/stonks/b.py").write_text("import stonks.pkg.d\n", encoding="utf-8")
    second = at.build_graph(repo, cache=cache)
    assert "stonks.a" in first.imports["stonks.b"]
    assert second.imports["stonks.b"] >= {"stonks.pkg.d"}
    assert "stonks.a" not in second.imports["stonks.b"]


def test_main_writes_json_and_github_outputs(repo, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(repo)
    changed = repo / "changed.txt"
    changed.write_text("src/stonks/b.py\n", encoding="utf-8")
    out = tmp_path / "gh_out.txt"
    assert at.main(["--files", str(changed), "--github-output", str(out), "--max-shards", "4"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["mode"] == "some"
    assert data["tests"] == ["tests/unit/test_b.py"]
    written = out.read_text(encoding="utf-8")
    assert "tests=some" in written
    assert "shards=[1]" in written
    assert 'selection=["tests/unit/test_b.py"]' in written


def test_main_runs_everything_when_git_fails(repo, capsys, monkeypatch):
    monkeypatch.chdir(repo)
    assert at.main(["--base", "no-such-ref"]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "all"


def test_the_real_repo_graph_finds_this_module():
    graph = at.build_graph(ROOT, cache=None)
    assert "tools.affected_tests" in graph.imports["tests.unit.test_affected_tests"]
    sel = at.select([at.Change("M", "tools/coverage_gate.py")], ROOT, graph=graph)
    assert sel.mode == "some"
    assert "tests/unit/test_tooling_gates.py" in sel.tests


def test_git_diff_against_a_base(tmp_path):
    root = _tree(tmp_path, BASE)
    git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run([*git, "add", "-A"], cwd=root, check=True)
    subprocess.run([*git, "commit", "-qm", "base"], cwd=root, check=True)
    (root / "src/stonks/pkg/d.py").write_text("X = 3\n", encoding="utf-8")
    subprocess.run([*git, "commit", "-qam", "change"], cwd=root, check=True)
    assert at.git_changes(root, "HEAD~1") == [at.Change("M", "src/stonks/pkg/d.py")]


def test_a_type_checking_import_does_not_count(repo):
    _tree(
        repo,
        {
            "src/stonks/hints.py": (
                "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n"
                "    from stonks.a import VALUE\n"
            ),
            "tests/unit/test_hints.py": "import stonks.hints\n",
        },
    )
    sel = _select(repo, "src/stonks/a.py")
    assert "tests/unit/test_hints.py" not in sel.tests


def test_an_import_inside_a_function_counts(repo):
    _tree(
        repo,
        {
            "src/stonks/late.py": "def f():\n    from stonks.pkg import d\n    return d\n",
            "tests/unit/test_late.py": "from stonks.late import f\n",
        },
    )
    sel = _select(repo, "src/stonks/pkg/d.py")
    assert sel.tests == ("tests/unit/test_c.py", "tests/unit/test_late.py")
    # Following no imports inside functions drops it (a tuning knob only).
    zero = at.select([at.Change("M", "src/stonks/pkg/d.py")], repo, durations={}, lazy_hops=0)
    assert zero.tests == ("tests/unit/test_c.py",)


def test_a_logger_name_is_not_an_import(repo):
    _tree(
        repo,
        {
            "src/stonks/logs.py": 'LOG = "stonks.a"\n',
            "tests/unit/test_logs.py": "import stonks.logs\n",
        },
    )
    sel = _select(repo, "src/stonks/a.py")
    assert "tests/unit/test_logs.py" not in sel.tests


def test_a_test_patch_target_is_an_import(repo):
    _tree(repo, {"tests/unit/test_patch.py": 'TARGET = "stonks.pkg.d.X"\n'})
    sel = _select(repo, "src/stonks/pkg/d.py")
    assert "tests/unit/test_patch.py" in sel.tests


def test_browser_journey_changes_are_left_to_the_e2e_workflow(repo):
    _tree(repo, {"tests/e2e/conftest.py": "", "tests/e2e/test_journey.py": ""})
    sel = _select(repo, "tests/e2e/conftest.py", "tests/e2e/test_journey.py")
    assert sel.mode == "none"
    assert "E2E" in sel.reason


def test_main_runs_every_shard_for_the_whole_suite(repo, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(repo)
    changed = repo / "changed.txt"
    changed.write_text("pyproject.toml\n", encoding="utf-8")
    out = tmp_path / "gh_out.txt"
    assert at.main(["--files", str(changed), "--github-output", str(out), "--max-shards", "4"]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "all"
    written = out.read_text(encoding="utf-8")
    assert "tests=all" in written
    assert "shards=[1,2,3,4]" in written
    assert "shard_count=4" in written
