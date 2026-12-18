"""The licence gate and the notices (tools/licence_check.py, REQ-OPS-CI-21).

Every test builds its own packages as dist-info folders in a temporary
directory and reads them through ``importlib.metadata``, so nothing reaches
the network and nothing depends on what happens to be installed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tools import licence_check as gate

ROOT = Path(__file__).resolve().parents[2]


def make_dist(
    site: Path,
    name: str,
    version: str = "1.0",
    *,
    expression: str | None = None,
    licence: str | None = None,
    classifiers: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    licence_text: str | None = None,
) -> None:
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True)
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    if expression:
        lines.append(f"License-Expression: {expression}")
    if licence:
        lines.append(f"License: {licence}")
    lines += [f"Classifier: {c}" for c in classifiers]
    lines += [f"Requires-Dist: {r}" for r in requires]
    record = [f"{info.name}/METADATA,,"]
    if licence_text is not None:
        (info / "licenses").mkdir()
        (info / "licenses" / "LICENSE").write_text(licence_text, encoding="utf-8")
        lines.append("License-File: LICENSE")
        record.append(f"{info.name}/licenses/LICENSE,,")
    (info / "METADATA").write_text("\n".join(lines) + "\n\n", encoding="utf-8")
    (info / "RECORD").write_text("\n".join(record) + "\n", encoding="utf-8")


# ---- naming the licence family ------------------------------------------------


@pytest.mark.parametrize(
    ("text", "families"),
    [
        ("MIT", set()),
        ("Apache-2.0 OR BSD-3-Clause", set()),
        ("(MPL-2.0 OR Apache-2.0)", set()),
        ("GPL-3.0-only", {"gpl"}),
        ("GPL-2.0-or-later WITH Classpath-exception-2.0", {"gpl"}),
        ("LGPL-3.0-or-later", {"lgpl"}),
        ("AGPL-3.0-only", {"agpl"}),
        ("SSPL-1.0", {"sspl"}),
        ("MIT OR GPL-3.0-only", set()),
        ("MIT AND GPL-2.0-only", {"gpl"}),
        ("LGPL-2.1-only OR GPL-2.0-only", {"lgpl"}),
        ("BSD-3-Clause AND (MIT OR AGPL-3.0-only)", set()),
        ("GNU General Public License v3 (GPLv3)", {"gpl"}),
        ("GNU Lesser General Public License v3 (LGPLv3)", {"lgpl"}),
        ("GNU Library or Lesser General Public License (LGPL)", {"lgpl"}),
        ("GNU Affero General Public License v3", {"agpl"}),
        ("Server Side Public License", {"sspl"}),
        ("Apache License 2.0 with Commons Clause", {"commons-clause"}),
        ("TotalsSplitView", set()),
    ],
)
def test_families_name_the_copyleft_terms(text: str, families: set[str]) -> None:
    assert gate.families(text) == frozenset(families)


# ---- reading a package's licence ----------------------------------------------


def test_the_licence_expression_wins_over_classifiers(tmp_path: Path) -> None:
    make_dist(
        tmp_path,
        "pkg",
        expression="MIT",
        classifiers=("License :: OSI Approved :: GNU General Public License v3 (GPLv3)",),
    )
    [dist] = gate.distributions([str(tmp_path)])
    found = gate.licence_of(dist)
    assert found.licence == "MIT"
    assert found.families == frozenset()


def test_several_licence_classifiers_are_alternatives(tmp_path: Path) -> None:
    make_dist(
        tmp_path,
        "dual",
        licence="Dual License",
        classifiers=(
            "License :: OSI Approved :: GNU General Public License v2 (GPLv2)",
            "License :: OSI Approved :: MIT License",
        ),
    )
    [dist] = gate.distributions([str(tmp_path)])
    assert gate.licence_of(dist).families == frozenset()


def test_a_short_licence_field_is_read_when_nothing_else_says(tmp_path: Path) -> None:
    make_dist(tmp_path, "old", licence="GPLv3")
    [dist] = gate.distributions([str(tmp_path)])
    found = gate.licence_of(dist)
    assert found.licence == "GPLv3"
    assert found.families == frozenset({"gpl"})


def test_a_package_that_names_no_licence_is_unknown(tmp_path: Path) -> None:
    make_dist(tmp_path, "mystery", licence="UNKNOWN")
    [dist] = gate.distributions([str(tmp_path)])
    assert gate.licence_of(dist).licence is None


def test_a_reviewed_package_carries_its_reviewed_licence(tmp_path: Path) -> None:
    make_dist(tmp_path, "peewee")
    [dist] = gate.distributions([str(tmp_path)])
    found = gate.licence_of(dist)
    assert found.licence == "MIT"
    assert found.reviewed


# ---- which packages ship --------------------------------------------------------


def shipped_site(tmp_path: Path) -> Path:
    make_dist(
        tmp_path,
        "stonks",
        expression="LicenseRef-All-Rights-Reserved",
        requires=("alpha", 'gamma; extra == "forecast"', 'winonly; sys_platform == "never"'),
    )
    make_dist(
        tmp_path, "alpha", expression="MIT", requires=('beta; extra == "speed"', "alpha-core")
    )
    make_dist(tmp_path, "alpha-core", expression="BSD-3-Clause")
    make_dist(tmp_path, "beta", expression="GPL-3.0-only")
    make_dist(tmp_path, "gamma", expression="AGPL-3.0-only")
    make_dist(tmp_path, "devtool", expression="GPL-3.0-only")
    return tmp_path


def test_only_the_root_projects_runtime_closure_ships(tmp_path: Path) -> None:
    site = shipped_site(tmp_path)
    names = [d.name for d in gate.shipped(gate.distributions([str(site)]), "stonks")]
    assert names == ["alpha", "alpha-core"]


def test_an_extra_asked_for_by_a_dependency_ships_too(tmp_path: Path) -> None:
    site = shipped_site(tmp_path)
    make_dist(site, "root2", expression="MIT", requires=("alpha[speed]",))
    names = [d.name for d in gate.shipped(gate.distributions([str(site)]), "root2")]
    assert names == ["alpha", "alpha-core", "beta"]


def test_installed_mode_takes_every_package_but_the_root(tmp_path: Path) -> None:
    site = shipped_site(tmp_path)
    names = [d.name for d in gate.installed(gate.distributions([str(site)]), "stonks")]
    assert names == ["alpha", "alpha-core", "beta", "devtool", "gamma"]


# ---- the Python package check --------------------------------------------------


def test_a_gpl_dependency_fails_and_names_the_package(tmp_path: Path) -> None:
    make_dist(tmp_path, "bad", expression="GPL-3.0-only")
    make_dist(tmp_path, "fine", expression="MIT")
    errors, _ = gate.check_packages(gate.distributions([str(tmp_path)]))
    assert len(errors) == 1
    assert "bad 1.0" in errors[0]
    assert "GPL-3.0-only" in errors[0]


@pytest.mark.parametrize("expression", ["AGPL-3.0-only", "SSPL-1.0"])
def test_agpl_and_sspl_dependencies_fail(tmp_path: Path, expression: str) -> None:
    make_dist(tmp_path, "bad", expression=expression)
    errors, _ = gate.check_packages(gate.distributions([str(tmp_path)]))
    assert len(errors) == 1


def test_a_commons_clause_dependency_fails(tmp_path: Path) -> None:
    make_dist(tmp_path, "vectorish", licence="Apache 2.0 with Commons Clause")
    errors, _ = gate.check_packages(gate.distributions([str(tmp_path)]))
    assert len(errors) == 1
    assert "Commons Clause" in errors[0]


def test_an_lgpl_dependency_used_unchanged_is_a_note_not_a_failure(tmp_path: Path) -> None:
    make_dist(tmp_path, "lesser", expression="LGPL-3.0-or-later")
    errors, notes = gate.check_packages(gate.distributions([str(tmp_path)]))
    assert errors == []
    assert any("lesser" in n for n in notes)


def test_a_package_with_no_licence_fails_until_reviewed(tmp_path: Path) -> None:
    make_dist(tmp_path, "mystery")
    errors, _ = gate.check_packages(gate.distributions([str(tmp_path)]))
    assert len(errors) == 1
    assert "names no licence" in errors[0]


# ---- the console's packages ------------------------------------------------------


def write_lock(path: Path, packages: dict[str, dict[str, object]]) -> Path:
    lock = {"lockfileVersion": 3, "packages": {"": {"name": "console"}, **packages}}
    path.write_text(json.dumps(lock), encoding="utf-8")
    return path


def test_console_packages_that_ship_are_checked_and_dev_tools_are_not(tmp_path: Path) -> None:
    lock = write_lock(
        tmp_path / "package-lock.json",
        {
            "node_modules/good": {"version": "1.0.0", "license": "(MPL-2.0 OR Apache-2.0)"},
            "node_modules/bad": {"version": "2.0.0", "license": "GPL-3.0"},
            "node_modules/builder": {"version": "3.0.0", "license": "GPL-3.0", "dev": True},
            "node_modules/maybe": {"version": "4.0.0", "license": "AGPL-3.0", "devOptional": True},
            "node_modules/nameless": {"version": "5.0.0"},
        },
    )
    errors = gate.check_npm(lock)
    assert len(errors) == 2
    assert any("bad 2.0.0" in e and "GPL-3.0" in e for e in errors)
    assert any("nameless 5.0.0" in e for e in errors)


# ---- copied code inside the source -----------------------------------------------


def test_copyleft_headers_inside_the_source_are_found(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "pkg").mkdir(parents=True)
    (src / "pkg" / "ported.py").write_text(
        "# SPDX-License-Identifier: LGPL-3.0-or-later\nx = 1\n", encoding="utf-8"
    )
    (src / "pkg" / "lesser.py").write_text(
        '"""Under the GNU Lesser General Public License."""\n', encoding="utf-8"
    )
    (src / "pkg" / "clean.py").write_text(
        "class TotalsSplitView:\n    '''GPL-free, says nothing.'''\n", encoding="utf-8"
    )
    found = gate.scan_source([src])
    assert sorted(Path(f.path).name for f in found) == ["lesser.py", "ported.py"]
    assert all(f.families == frozenset({"lgpl"}) for f in found)


# ---- the third_party folder --------------------------------------------------------


def test_a_third_party_folder_needs_a_licence_and_a_readme_naming_real_files(
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ported.py").write_text("x = 1\n", encoding="utf-8")
    third = tmp_path / "third_party"
    good = third / "good"
    good.mkdir(parents=True)
    (good / "LICENSE").write_text("MIT License\n\nPermission is hereby granted", encoding="utf-8")
    (good / "README.md").write_text("Ported into `src/ported.py`.\n", encoding="utf-8")
    nolicence = third / "nolicence"
    nolicence.mkdir()
    (nolicence / "README.md").write_text("Ported into `src/ported.py`.\n", encoding="utf-8")
    missing = third / "missing"
    missing.mkdir()
    (missing / "LICENSE").write_text("MIT License", encoding="utf-8")
    (missing / "README.md").write_text("Ported into `src/gone.py`.\n", encoding="utf-8")
    copyleft = third / "copyleft"
    copyleft.mkdir()
    (copyleft / "LICENSE").write_text("GNU GENERAL PUBLIC LICENSE\nVersion 3", encoding="utf-8")
    (copyleft / "README.md").write_text("Ported into `src/ported.py`.\n", encoding="utf-8")

    problems = gate.check_third_party(tmp_path)
    assert len(problems) == 3
    assert any("nolicence" in p and "LICENSE" in p for p in problems)
    assert any("src/gone.py" in p for p in problems)
    assert any("copyleft" in p for p in problems)


# ---- the notices file the image ships ----------------------------------------------


def test_notices_list_each_package_with_its_licence_text_in_name_order(tmp_path: Path) -> None:
    make_dist(tmp_path, "zeta", "2.0", expression="MIT", licence_text="Copyright Zeta people")
    make_dist(tmp_path, "alpha", "1.5", expression="BSD-3-Clause")
    text = gate.render_notices(gate.distributions([str(tmp_path)]))
    assert text.index("alpha 1.5") < text.index("zeta 2.0")
    assert "Copyright Zeta people" in text
    assert "BSD-3-Clause" in text


def test_main_writes_the_notices_and_fails_on_a_blocked_package(tmp_path: Path) -> None:
    site = tmp_path / "site"
    make_dist(site, "stonks", expression="LicenseRef-All-Rights-Reserved", requires=("ok",))
    make_dist(site, "ok", expression="MIT")
    out = tmp_path / "NOTICES.txt"
    assert gate.main(["--installed", "--path", str(site), "--notices", str(out)]) == 0
    assert "ok 1.0" in out.read_text(encoding="utf-8")
    assert "stonks" not in out.read_text(encoding="utf-8").split("\n\n", 1)[1]

    make_dist(site, "bad", expression="GPL-3.0-only")
    assert gate.main(["--installed", "--path", str(site), "--notices", str(out)]) == 1


# ---- this repository ----------------------------------------------------------------


def test_this_repository_passes_its_own_gate() -> None:
    assert gate.main(["--root", str(ROOT)]) == 0


def test_the_qlib_port_is_listed_in_third_party() -> None:
    readme = (ROOT / "third_party" / "qlib" / "README.md").read_text(encoding="utf-8")
    assert "src/stonks/factors/library/alpha158.py" in readme
    assert "MIT" in (ROOT / "third_party" / "qlib" / "LICENSE").read_text(encoding="utf-8")


def test_ci_lint_runs_the_licence_gate() -> None:
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    runs = [s.get("run", "") for s in ci["jobs"]["lint"]["steps"]]
    assert any("tools.licence_check" in r for r in runs)


def test_the_image_ships_the_notices() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "licence_check.py" in dockerfile
    assert "THIRD_PARTY_LICENSES.txt" in dockerfile
    assert "THIRD_PARTY_NOTICES.md" in dockerfile
    assert "third_party" in dockerfile
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "!THIRD_PARTY_NOTICES.md" in dockerignore
    smoke = (ROOT / "deploy" / "scripts" / "image-smoke.sh").read_text(encoding="utf-8")
    assert "THIRD_PARTY_LICENSES.txt" in smoke
