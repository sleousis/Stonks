"""The pull request journey selector in ``tools/affected_e2e.py``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tools import affected_e2e as ae

ROOT = Path(__file__).resolve().parents[2]
E2E = ROOT / "tests" / "e2e"


def _select(*paths: str) -> ae.Selection:
    return ae.select(list(paths), ROOT)


# ---- What runs nothing --------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "docs/operations.md",
        "docs/requirements/ops.md",
        "README.md",
        "CONTRIBUTING.md",
        "tests/unit/test_something.py",
        "tests/integration/api/test_portfolios.py",
        "web/src/app/pages/strategies/strategies.page.spec.ts",
        "web/src/app/shared/metrics.spec.ts",
        "deploy/compose.yaml",
        "infra/terraform/hetzner/main.tf",
        "tools/pyright_gate.py",
    ],
)
def test_changes_no_journey_reaches_run_none(path):
    sel = _select(path)
    assert sel.mode == "none", sel.reason
    assert sel.tests == ()


def test_a_docs_site_change_runs_its_journey():
    assert _select("docs/site/style.css").tests == ("tests/e2e/test_docs_site.py",)


def test_a_docs_and_requirements_change_runs_none():
    assert _select("docs/roadmap.md", "docs/requirements/ux.md").mode == "none"


# ---- What runs everything -----------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "web/src/app/core/http/api-client.ts",
        "web/src/app/shared/ui/button.ts",
        "web/src/app/shell/shell.ts",
        "web/src/app/app.routes.ts",
        "web/src/app/api/generated/models.ts",
        "web/src/styles.scss",
        "web/package.json",
        "web/package-lock.json",
        "web/angular.json",
        "src/stonks/api/app.py",
        "src/stonks/api/routers/__init__.py",
        "src/stonks/app/services.py",
        "src/stonks/auth/sessions.py",
        "src/stonks/api/routers/auth.py",
        "src/stonks/core/types.py",
        "src/stonks/store/lake.py",
        "src/stonks/config.py",
        "src/stonks/cli.py",
        "config/default.toml",
        "pyproject.toml",
        "uv.lock",
        "tests/conftest.py",
        "tests/e2e/conftest.py",
        "tests/e2e/stack.py",
        "tests/e2e/fake_market.py",
        ".github/workflows/e2e.yml",
        ".github/workflows/ci.yml",
        "tools/affected_e2e.py",
        "tools/ci_shards.py",
        "src/stonks/some_new_package/thing.py",
        "web/src/app/pages/some-new-page/page.ts",
        "a-new-top-level-file.txt",
    ],
)
def test_shared_or_unknown_changes_run_everything(path):
    sel = _select(path)
    assert sel.mode == "all", sel.reason


def test_one_shared_file_runs_everything_whatever_else_changed():
    sel = _select("docs/guide.md", "web/src/app/pages/strategies/x.ts", "uv.lock")
    assert sel.mode == "all"


# ---- What runs some -----------------------------------------------------------


def test_a_whats_new_note_alone_runs_no_journey_and_its_page_runs_the_account_ones():
    note = "src/stonks/whats_new/notes/2026-12-08-x.toml"
    assert _select(note).mode == "none"
    assert "tests/e2e/test_journeys_account.py" in _select("src/stonks/whats_new/notes.py").tests


def test_a_backend_change_runs_its_area_without_the_smoke_set():
    sel = _select("src/stonks/api/routers/screener.py")
    assert sel.mode == "some"
    assert "tests/e2e/test_journeys_calendar_screener.py" in sel.tests
    assert not set(ae.SMOKE) & set(sel.tests)
    assert "tests/e2e/test_achat_turn.py" not in sel.tests


def test_a_backend_package_change_runs_its_area():
    sel = _select("src/stonks/assistant/agent.py")
    assert sel.mode == "some"
    assert "tests/e2e/test_achat_turn.py" in sel.tests
    assert "tests/e2e/test_journeys_screener.py" not in sel.tests


def test_a_console_page_change_runs_its_area_and_the_smoke_set():
    sel = _select("web/src/app/pages/universes/universes.page.ts")
    assert sel.mode == "some"
    assert "tests/e2e/test_journeys_universes.py" in sel.tests
    assert set(ae.SMOKE) <= set(sel.tests)


def test_a_console_api_service_runs_its_area():
    sel = _select("web/src/app/api/screener.service.ts")
    assert sel.mode == "some"
    assert "tests/e2e/test_journeys_calendar_screener.py" in sel.tests
    assert set(ae.SMOKE) <= set(sel.tests)


def test_a_cli_module_runs_the_smoke_set():
    """``stonks serve`` imports every CLI module, so one breaking stops the server."""
    sel = _select("src/stonks/cli_tca.py")
    assert sel.mode == "some"
    assert set(sel.tests) == set(ae.SMOKE)


def test_a_changed_journey_runs_itself_and_its_importers():
    sel = _select("tests/e2e/test_chat_shell.py")
    assert sel.mode == "some"
    assert "tests/e2e/test_chat_shell.py" in sel.tests
    # test_chat_core imports helpers from test_chat_shell.
    assert "tests/e2e/test_chat_core.py" in sel.tests
    assert "tests/e2e/test_journeys_universes.py" not in sel.tests


def test_a_changed_helper_runs_the_journeys_that_import_it():
    sel = _select("tests/e2e/achat.py")
    assert sel.mode == "some"
    assert "tests/e2e/test_achat_turn.py" in sel.tests
    assert "tests/e2e/achat.py" not in sel.tests


def test_a_deleted_journey_runs_none():
    assert _select("tests/e2e/test_gone_for_good.py").mode == "none"


def test_selected_files_are_sorted_unique_test_modules():
    sel = _select(
        "src/stonks/api/routers/strategies.py",
        "src/stonks/registry/store.py",
        "web/src/app/pages/strategies/x.ts",
    )
    assert sel.mode == "some"
    assert list(sel.tests) == sorted(set(sel.tests))
    assert all(Path(ROOT, t).is_file() and Path(t).name.startswith("test_") for t in sel.tests)


def test_a_selection_of_every_journey_is_all():
    every = [p.relative_to(ROOT).as_posix() for p in sorted(E2E.glob("test_*.py"))]
    assert _select(*every).mode == "all"


# ---- The area table -----------------------------------------------------------


def test_every_area_test_pattern_names_a_real_journey():
    files = {p.name for p in E2E.glob("test_*.py")}
    for area in ae.AREAS:
        for pattern in area.tests:
            matched = [f for f in files if Path(f).match(pattern)]
            assert matched, f"{area.name}: {pattern} matches no journey"
    for name in ae.SMOKE:
        assert (ROOT / name).is_file(), name


def test_the_smoke_set_covers_shell_sign_in_kill_switch_and_money_keys():
    text = "\n".join((ROOT / n).read_text(encoding="utf-8") for n in ae.SMOKE)
    for needle in ("/login", "halts/kill", "money_keys", "/orders/approvals"):
        assert needle in text or needle in " ".join(ae.SMOKE)


# ---- Shards and output --------------------------------------------------------


def test_a_small_selection_takes_one_shard():
    assert ae.shards_for(["tests/e2e/test_journeys_options.py"], ROOT, 3) == 1


def test_the_whole_suite_takes_every_shard():
    every = [p.relative_to(ROOT).as_posix() for p in sorted(E2E.glob("test_*.py"))]
    assert ae.shards_for(every, ROOT, 3) == 3


def test_main_writes_the_github_outputs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    changed = tmp_path / "changed.txt"
    changed.write_text("M\tsrc/stonks/api/routers/universes.py\n", encoding="utf-8")
    out = tmp_path / "out.txt"
    assert ae.main(["--files", str(changed), "--github-output", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "some"
    lines = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())
    assert lines["tests"] == "some"
    assert lines["run"] == "true"
    assert json.loads(lines["shards"]) == list(range(1, int(lines["shard_count"]) + 1))
    assert "tests/e2e/test_journeys_universes.py" in json.loads(lines["selection"])


def test_main_runs_everything_when_it_cannot_read_the_changes(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    out = tmp_path / "out.txt"
    assert ae.main(["--files", str(tmp_path / "missing.txt"), "--github-output", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "tests=all" in text
    assert "shard_count=3" in text


def test_main_reports_none_for_docs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    changed = tmp_path / "changed.txt"
    changed.write_text("docs/guide.md\n", encoding="utf-8")
    out = tmp_path / "out.txt"
    assert ae.main(["--files", str(changed), "--github-output", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "tests=none" in text
    assert "run=false" in text


# ---- The workflow -------------------------------------------------------------


def test_the_workflow_runs_everything_off_pull_requests_and_nightly():
    flow = yaml.safe_load((ROOT / ".github/workflows/e2e.yml").read_text(encoding="utf-8"))
    triggers = flow[True] if True in flow else flow["on"]
    assert "schedule" in triggers
    script = "\n".join(s.get("run", "") for s in flow["jobs"]["changes"]["steps"])
    assert "tools.affected_e2e" in script
    assert 'if [ "$EVENT" != pull_request ]' in script
    # Perf runs on the whole suite only; the required check keeps its name.
    assert "tests == 'all'" in flow["jobs"]["perf"]["if"]
    assert flow["jobs"]["e2e"]["if"] == "always()"
