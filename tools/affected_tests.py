"""Pick the test modules a pull request can affect.

CI runs the whole Python suite on every push to main and every night. A
pull request runs only the test modules its changes can reach:

1. Every Python file under ``src/stonks``, ``tests`` and ``tools`` is parsed
   once (``ast``, cached by content hash) for the modules it imports, at the
   top or inside a function, plus the parent packages each import runs.
   Imports under ``if TYPE_CHECKING:`` never run and do not count. A string
   such as ``"stonks.cli.lab:app"`` counts as an import, and so does every
   first-party dotted string in a module that imports by name or in a test
   (patch targets), so lazy ``importlib`` loads are followed. A module that
   discovers plugins with ``pkgutil.iter_modules`` depends on every module
   of the packages it scans. A test module also depends on the
   ``conftest.py`` files above it (their patch targets are global patches
   and do not count).
2. A changed Python file selects every test module that reaches it through
   that graph, directly or transitively. A renamed or deleted module selects
   the files that still import its old name.
3. A changed file that is not Python selects the modules that name it (a
   string with its path, its file name, or a folder of at least two parts
   above it, also when written as ``ROOT / "web" / "src"``), plus the
   modules of the package it sits in.

Some changes run the whole suite: conftest files, ``pyproject.toml``,
``uv.lock``, ``tools/ci_*`` and this file, the workflows,
``config/default.toml``, the migrations, the shared fixtures under
``tests/fixtures`` and ``tests/fakes``, and the shared helpers directly in
``tests/``. So does a selection that would cost more than half the suite's
measured seconds (``tools/test_durations.json``). A change to docs alone
runs no tests. The browser journeys under ``tests/e2e`` (their conftest
too) belong to the E2E workflow and are never selected here.

Anything the tool cannot decide (git fails, a file does not parse) runs the
whole suite. Running too much is safe; running too little is not.

    uv run python -m tools.affected_tests --base origin/main          # this branch
    uv run python -m tools.affected_tests --files changed.txt --github-output "$GITHUB_OUTPUT"

The tool uses only the standard library, so CI can run it before
installing anything.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import re
import subprocess
import sys
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from tools.ci_shards import OPT_IN_DIRS, find_test_files, load_durations, weights

#: Where parsed imports are cached between runs, relative to the repo root.
CACHE_FILE = Path(".pytest_cache") / "affected_tests_graph.json"

#: Bump when the parse result changes shape, so old caches are ignored.
CACHE_VERSION = 4

#: The roots whose Python files form the graph: (folder, module prefix).
SOURCE_ROOTS = (("src/stonks", "stonks"), ("tests", "tests"), ("tools", "tools"))

#: A selection that costs more than this share of the suite runs it all.
HALF = 0.5

#: How many imports inside a function (or loads by name) to follow from a
#: test's import closure. ``None`` follows them all.
LAZY_HOPS: int | None = None

#: Changed paths that run the whole suite, as (pattern, why). Patterns are
#: regular expressions over the repo-relative POSIX path.
RUN_ALL: tuple[tuple[str, str], ...] = (
    (r"(^|/)conftest\.py$", "a conftest file"),
    (r"^pyproject\.toml$", "the project settings"),
    (r"^uv\.lock$", "the locked dependencies"),
    (r"^tools/ci_[^/]*$", "the CI tooling"),
    (r"^tools/affected_tests\.py$", "the test selector"),
    (r"^\.github/workflows/", "a workflow"),
    (r"^config/default\.toml$", "the shipped settings"),
    (r"(^|/)migrations_(duckdb|sqlite)/", "a migration"),
    (r"^tests/fixtures/", "a shared fixture"),
    (r"^tests/fakes/", "a shared fake"),
    (r"^tests/[^/]*\.py$", "a shared test helper"),
)

Mode = Literal["all", "none", "some"]


@dataclass(frozen=True)
class Change:
    """One changed path. ``old`` is the path before a rename."""

    status: str
    path: str
    old: str | None = None


@dataclass(frozen=True)
class Selection:
    """What to run: ``all`` of the suite, ``none`` of it, or ``some`` tests."""

    mode: Mode
    tests: tuple[str, ...] = ()
    reason: str = ""


@dataclass
class Graph:
    """The import graph of the repo's Python files.

    ``files`` maps a module name to its repo path, ``imports`` a module to
    the modules its import runs (top level, parent packages, plugins it
    discovers), ``lazy`` a module to the modules it imports only inside a
    function or loads by name, ``raw`` a module to every first-party name
    it imports (also names that no longer exist), ``paths`` a module to the
    file path fragments its strings name.
    """

    files: dict[str, str] = field(default_factory=dict)
    imports: dict[str, set[str]] = field(default_factory=dict)
    lazy: dict[str, set[str]] = field(default_factory=dict)
    raw: dict[str, set[str]] = field(default_factory=dict)
    paths: dict[str, set[str]] = field(default_factory=dict)
    packages: set[str] = field(default_factory=set)


# ---- Parsing ----------------------------------------------------------------

_FIRST_PARTY = re.compile(r"^(stonks|tests|tools)(\.[A-Za-z_]\w*)+(:[A-Za-z_]\w*)?$")


def module_name(path: str) -> str | None:
    """``src/stonks/a/b.py`` -> ``stonks.a.b``; ``__init__.py`` names the package."""
    p = PurePosixPath(path)
    if p.suffix != ".py":
        return None
    for folder, prefix in SOURCE_ROOTS:
        try:
            rel = p.relative_to(folder)
        except ValueError:
            continue
        parts = list(rel.with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts.pop()
        return ".".join([prefix, *parts])
    return None


def _path_fragments(tree: ast.AST) -> set[str]:
    """File path fragments a module names: string constants with a dot or a
    slash, and runs of string constants joined with ``/`` (``ROOT / "web" /
    "src"`` gives ``web/src``)."""
    found: set[str] = set()

    def chain(node: ast.expr) -> list[str | None]:
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return chain(node.left) + chain(node.right)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        return [None]

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.strip().replace("\\", "/").strip("/")
            if 2 < len(text) < 200 and "\n" not in text and ("/" in text or "." in text):
                found.add(text)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            run: list[str] = []
            for part in [*chain(node), None]:
                if part is None:
                    if len(run) >= 2:
                        found.add("/".join(p.strip("/") for p in run))
                    run = []
                else:
                    run.append(part)
    return found


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _runtime_nodes(tree: ast.AST) -> Iterable[tuple[ast.AST, bool]]:
    """Every node with whether it sits inside a function (runs only when
    called), except the body of ``if TYPE_CHECKING:`` blocks, which never
    runs (their ``else`` branch does)."""
    stack: list[tuple[ast.AST, bool]] = [(tree, False)]
    while stack:
        node, lazy = stack.pop()
        yield node, lazy
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            stack.extend((child, lazy) for child in node.orelse)
            continue
        inner = lazy or isinstance(node, _FUNCTIONS)
        stack.extend((child, inner) for child in ast.iter_child_nodes(node))


def parse_module(path: Path, name: str, is_package: bool) -> dict[str, list[str]]:
    """Imports, discovery and path fragments of one file, as JSON-ready lists.

    ``imports`` are absolute dotted names (``from a import b`` gives ``a``
    and ``a.b``), ``discovers`` the names whose ``__path__`` the module
    scans (``.`` for its own package), ``strings`` first-party dotted names
    in string constants.
    """
    source = path.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(source, filename=str(path))
    package = name if is_package else name.rpartition(".")[0]
    imports: set[str] = set()
    lazy_imports: set[str] = set()
    bound: dict[str, str] = {}

    def absolute(module: str | None, level: int) -> str:
        if level == 0:
            return module or ""
        base = package.split(".")
        if level > 1:
            base = base[: len(base) - (level - 1)]
        return ".".join([*base, module] if module else base)

    for node, lazy in _runtime_nodes(tree):
        into = lazy_imports if lazy else imports
        if isinstance(node, ast.Import):
            for alias in node.names:
                into.add(alias.name)
                if alias.asname:
                    bound[alias.asname] = alias.name
                else:
                    bound[alias.name.split(".")[0]] = alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            base = absolute(node.module, node.level)
            into.add(base)
            for alias in node.names:
                if alias.name != "*":
                    full = f"{base}.{alias.name}" if base else alias.name
                    into.add(full)
                    bound[alias.asname or alias.name] = full

    # A first-party dotted string is an import where something loads it by
    # name: a "module:attr" path, any string in a module that imports by
    # name, or a test's patch target. Logger names in other modules are not.
    # A conftest's patch targets are global patches, not dependencies.
    scans = "iter_modules(" in source or "walk_packages(" in source
    loads_by_name = scans or "import_module(" in source or "__import__(" in source
    is_test = name.startswith("tests.")
    is_conftest = name.endswith(".conftest") or name == "conftest"
    strings: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.strip()
            if not _FIRST_PARTY.match(text) or is_conftest:
                continue
            if ":" in text or loads_by_name or is_test:
                strings.add(text.partition(":")[0])

    discovers: set[str] = set()
    if scans:
        scanned = {
            node.value.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and node.attr == "__path__"
            and isinstance(node.value, ast.Name)
        }
        if "__package__" in source or any(
            isinstance(node, ast.Name) and node.id == "__path__" for node in ast.walk(tree)
        ):
            discovers.add(".")
        for name_ in scanned:
            if name_ in bound:
                discovers.add(bound[name_])
            else:
                # A parameter or a computed value: any package the module
                # imports or names may be the one it scans.
                discovers.update(bound.values())
                discovers.update(strings)
        if not scanned:
            discovers.update(strings)

    return {
        "imports": sorted(i for i in imports if i),
        "lazy": sorted(i for i in lazy_imports - imports if i),
        "discovers": sorted(discovers),
        "strings": sorted(strings),
        "paths": sorted(_path_fragments(tree)),
    }


def _python_files(root: Path) -> dict[str, tuple[str, bool]]:
    """Module name -> (repo path, is package) for every graph file."""
    out: dict[str, tuple[str, bool]] = {}
    for folder, _ in SOURCE_ROOTS:
        base = root / folder
        if not base.is_dir():
            continue
        for file in sorted(base.rglob("*.py")):
            rel = file.relative_to(root).as_posix()
            if "__pycache__" in rel:
                continue
            name = module_name(rel)
            if name is not None:
                out[name] = (rel, file.name == "__init__.py")
    return out


def _load_cache(cache: Path | None) -> dict[str, dict]:
    if cache is None or not cache.is_file():
        return {}
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if data.get("version") != CACHE_VERSION:
        return {}
    return data.get("files", {})


def build_graph(root: Path, cache: Path | None = CACHE_FILE) -> Graph:
    """Parse every graph file (reusing ``cache`` for unchanged ones)."""
    cache_path = None if cache is None else (cache if cache.is_absolute() else root / cache)
    old = _load_cache(cache_path)
    fresh: dict[str, dict] = {}
    files = _python_files(root)
    parsed: dict[str, dict[str, list[str]]] = {}
    for name, (rel, is_package) in files.items():
        path = root / rel
        digest = hashlib.sha1(path.read_bytes()).hexdigest()
        entry = old.get(rel)
        if entry is None or entry.get("sha") != digest or entry.get("name") != name:
            entry = {"sha": digest, "name": name, **parse_module(path, name, is_package)}
        fresh[rel] = entry
        parsed[name] = entry
    if cache_path is not None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps({"version": CACHE_VERSION, "files": fresh}), encoding="utf-8"
            )
        except OSError:
            pass

    graph = Graph(files={n: f for n, (f, _) in files.items()})
    graph.packages = {n for n, (_, pkg) in files.items() if pkg}
    children: dict[str, set[str]] = {}
    for name in files:
        parent = name.rpartition(".")[0]
        if parent:
            children.setdefault(parent, set()).add(name)

    def known(dotted: str) -> str | None:
        """The longest known module that ``dotted`` names or sits in."""
        parts = dotted.split(".")
        while parts:
            candidate = ".".join(parts)
            if candidate in files:
                return candidate
            parts.pop()
        return None

    def with_parents(module: str) -> set[str]:
        out = set()
        parts = module.split(".")
        for i in range(1, len(parts) + 1):
            prefix = ".".join(parts[:i])
            if prefix in files:
                out.add(prefix)
        return out

    conftests = {
        name: PurePosixPath(rel).parent.as_posix()
        for name, (rel, _) in files.items()
        if rel.endswith("/conftest.py")
    }

    for name, entry in parsed.items():
        rel = files[name][0]
        own_package = name if files[name][1] else name.rpartition(".")[0]
        deps: set[str] = set()
        lazy: set[str] = set()
        raw: set[str] = set()
        # A test's strings are patch targets it loads when it runs; a
        # source module's strings are loaded by name when called.
        eager = [*entry["imports"], *(entry["strings"] if rel.startswith("tests/") else [])]
        late = [*entry["lazy"], *([] if rel.startswith("tests/") else entry["strings"])]
        for dotted, into in [*((d, deps) for d in eager), *((d, lazy) for d in late)]:
            if dotted.split(".")[0] in ("stonks", "tests", "tools"):
                raw.add(dotted)
            target = known(dotted)
            if target is not None:
                into |= with_parents(target)
        for scanned in entry["discovers"]:
            pkg = own_package if scanned == "." else scanned
            if pkg in graph.packages:
                deps |= children.get(pkg, set())
        deps |= with_parents(name)
        # A test module runs the conftest files of its folder and above.
        if rel.startswith("tests/"):
            folder = PurePosixPath(rel).parent.as_posix()
            for conf, conf_dir in conftests.items():
                if conf != name and (folder == conf_dir or folder.startswith(conf_dir + "/")):
                    deps.add(conf)
        deps.discard(name)
        graph.imports[name] = deps
        graph.lazy[name] = lazy - deps - {name}
        graph.raw[name] = raw
        graph.paths[name] = set(entry["paths"])
    return graph


# ---- Selection --------------------------------------------------------------


def docs_only(path: str) -> bool:
    """A file no test reads: docs and Markdown, except the generated docs
    (``docs/api``, ``docs/site``) and Markdown under ``src`` or ``tests``.
    Matches the ``changes`` job in ``.github/workflows/ci.yml``."""
    if path.startswith(("docs/api/", "docs/site/", "src/", "tests/")):
        return False
    return path.startswith("docs/") or path.endswith(".md")


def run_all_reason(path: str) -> str | None:
    for pattern, why in RUN_ALL:
        if re.search(pattern, path):
            return f"{path} is {why}"
    return None


def _is_test_module(path: str) -> bool:
    name = PurePosixPath(path).name
    return path.startswith("tests/") and (
        (name.startswith("test_") or name.endswith("_test.py")) and name.endswith(".py")
    )


def _names_path(fragments: Iterable[str], path: str) -> bool:
    """Does any fragment name ``path``, its file name or a folder above it?"""
    p = PurePosixPath(path)
    for frag in fragments:
        tail = frag == path or path.endswith("/" + frag)
        if tail and ("/" in frag or "." in frag):
            return True
        if frag == p.name:
            return True
        if frag.count("/") >= 1 and path.startswith(frag + "/"):
            return True
    return False


def _old_names(path: str) -> set[str]:
    name = module_name(path)
    return {name} if name else set()


def select(
    changes: Sequence[Change],
    root: Path,
    *,
    graph: Graph | None = None,
    durations: dict[str, float] | None = None,
    half: float = HALF,
    lazy_hops: int | None = LAZY_HOPS,
) -> Selection:
    """The test modules ``changes`` can affect."""
    if not changes:
        return Selection("none", reason="no changed files")
    # The browser journeys and their conftest belong to the E2E workflow.
    opt_in = tuple(d + "/" for d in OPT_IN_DIRS)
    changes = [
        c
        for c in changes
        if not (c.path.startswith(opt_in) and (c.old or c.path).startswith(opt_in))
    ]
    if not changes:
        return Selection(
            "none", reason="only the browser journeys changed (the E2E workflow runs them)"
        )
    for change in changes:
        for path in filter(None, (change.path, change.old)):
            why = run_all_reason(path)
            if why:
                return Selection("all", reason=why)
    relevant = [
        c for c in changes if not (docs_only(c.path) and (c.old is None or docs_only(c.old)))
    ]
    if not relevant:
        return Selection("none", reason="only docs changed")

    graph = graph or build_graph(root)
    by_path = {f: n for n, f in graph.files.items()}
    reverse: dict[str, set[str]] = {}
    for name, deps in graph.imports.items():
        for dep in deps:
            reverse.setdefault(dep, set()).add(name)
    reverse_lazy: dict[str, set[str]] = {}
    for name, deps in graph.lazy.items():
        for dep in deps:
            reverse_lazy.setdefault(dep, set()).add(name)

    seeds: set[str] = set()
    gone: set[str] = set()
    for change in relevant:
        for path in filter(None, (change.path, change.old)):
            exists = (root / path).is_file()
            if path in by_path and exists:
                seeds.add(by_path[path])
                continue
            if path.endswith(".py"):
                gone |= _old_names(path)
                continue
            # Not Python: the modules that name it, and its package.
            seeds |= {n for n, frags in graph.paths.items() if _names_path(frags, path)}
            folder = PurePosixPath(path).parent.as_posix()
            package = module_name(folder + "/__init__.py")
            if package in graph.packages:
                seeds.add(package)
                seeds |= {n for n in graph.files if n.rpartition(".")[0] == package}
            elif path.startswith("tests/"):
                seeds |= {
                    n
                    for n, f in graph.files.items()
                    if f.startswith(folder + "/") and _is_test_module(f)
                }
    for name in gone:
        for module, raw in graph.raw.items():
            if any(r == name or r.startswith(name + ".") for r in raw):
                seeds.add(module)

    def importers(start: Iterable[str]) -> set[str]:
        found: set[str] = set()
        queue = deque(start)
        while queue:
            name = queue.popleft()
            if name not in found:
                found.add(name)
                queue.extend(reverse.get(name, ()))
        return found

    reached = importers(seeds)
    hops = 0
    while lazy_hops is None or hops < lazy_hops:
        callers = {c for n in reached for c in reverse_lazy.get(n, ())} - reached
        if not callers:
            break
        reached |= importers(callers)
        hops += 1

    tests = sorted(
        graph.files[n]
        for n in reached
        if n in graph.files
        and _is_test_module(graph.files[n])
        and not graph.files[n].startswith(opt_in)
    )
    if not tests:
        return Selection("none", reason="no test module reaches the changed files")

    cost = suite_cost(root, durations)
    total = sum(cost.values())
    chosen = sum(cost.get(t, 0.0) for t in tests)
    if total > 0 and chosen > half * total:
        return Selection(
            "all",
            reason=f"the selection is {chosen / total:.0%} of the suite, more than half",
        )
    return Selection("some", tuple(tests), f"{len(tests)} test modules reach the changed files")


def suite_cost(root: Path, durations: dict[str, float] | None = None) -> dict[str, float]:
    """Expected seconds per test module of ``tests/`` (see ``tools.ci_shards``)."""
    tests = root / "tests"
    if not tests.is_dir():
        return {}
    if durations is None:
        durations = load_durations(root)
    return weights(find_test_files(tests, root), root, durations, tests=tests)


def shard_count(selected: float, total: float, max_shards: int) -> int:
    """Shards for ``selected`` seconds, so no shard is slower than in a
    full run of ``total`` seconds over ``max_shards``."""
    if total <= 0 or selected <= 0:
        return 1
    per_shard = total / max_shards
    return max(1, min(max_shards, math.ceil(selected / per_shard - 1e-9)))


# ---- Input ------------------------------------------------------------------


def parse_changes(text: str) -> list[Change]:
    """``git diff --name-status`` lines, or one plain path per line."""
    out: list[Change] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) == 1:
            out.append(Change("M", parts[0].strip()))
            continue
        status = parts[0].strip()[:1]
        if status in ("R", "C") and len(parts) >= 3:
            out.append(Change(status, parts[2], parts[1] if status == "R" else None))
        else:
            out.append(Change(status, parts[-1]))
    return out


def git_changes(root: Path, base: str, head: str = "HEAD") -> list[Change]:
    """The changes from the merge base of ``base`` and ``head`` to ``head``."""
    result = subprocess.run(
        ["git", "diff", "--name-status", "-M", f"{base}...{head}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return parse_changes(result.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.affected_tests", description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--base", help="git ref to diff against (merge base to HEAD)")
    source.add_argument("--files", help="file of changed paths or name-status lines ('-' = stdin)")
    parser.add_argument("--max-shards", type=int, default=4)
    parser.add_argument("--github-output", help="append tests=, shards=, selection= to this file")
    args = parser.parse_args(argv)
    root = Path(".")

    try:
        if args.files:
            text = (
                sys.stdin.read()
                if args.files == "-"
                else Path(args.files).read_text(encoding="utf-8")
            )
            changes = parse_changes(text)
        else:
            changes = git_changes(root, args.base or "origin/main")
        selection = select(changes, root)
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
        selection = Selection("all", reason=f"could not decide ({exc}), running everything")

    cost = suite_cost(root)
    total = sum(cost.values())
    if selection.mode == "some":
        chosen = sum(cost.get(t, 0.0) for t in selection.tests)
        shards = shard_count(chosen, total, args.max_shards)
    else:
        chosen = total if selection.mode == "all" else 0.0
        shards = args.max_shards
    report = {
        "mode": selection.mode,
        "reason": selection.reason,
        "tests": list(selection.tests),
        "seconds": round(chosen, 1),
        "suite_seconds": round(total, 1),
        "shards": shards,
    }
    print(json.dumps(report, indent=2))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as out:
            out.write(f"tests={selection.mode}\n")
            out.write(f"shards={json.dumps(list(range(1, shards + 1)), separators=(',', ':'))}\n")
            out.write(f"shard_count={shards}\n")
            out.write(f"selection={json.dumps(list(selection.tests), separators=(',', ':'))}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
