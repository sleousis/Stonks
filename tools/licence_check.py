"""Check the licences of what Stonks ships, and write the notices (REQ-OPS-CI-21).

Stonks is all rights reserved, and the public repository and the Docker
images count as distribution. So nothing it ships may carry a licence that
would pull Stonks under its terms. The open source study
(``docs/design/open-source-adopt-or-build.md``) sets the rules this gate
enforces:

- A Python package that ships (the runtime closure of the ``stonks``
  project, or every package in the image) fails when its licence is GPL,
  AGPL, SSPL or carries the Commons Clause. An LGPL package used unchanged
  is allowed and reported as a note.
- A console package that ships (``web/package-lock.json`` without the dev
  tools) fails on the same licences and on LGPL, because the build bundles
  its code into our own files.
- A package that names no licence fails until someone checks its upstream
  licence and records it in ``REVIEWED`` below.
- Code inside ``src/`` and ``web/src/`` fails when it carries a GPL, LGPL,
  AGPL, SSPL or Commons Clause header: copied copyleft code stays copyleft.
- Each folder under ``third_party/`` holds the licence of one upstream
  project and a README naming the files ported from it. The licence must be
  permissive and the named files must exist.

Usage::

    python -m tools.licence_check                 # the CI lint job
    python tools/licence_check.py --installed --notices OUT   # the image build

``--installed`` checks every installed package but the project itself, which
is what the image's virtual environment holds, and ``--notices`` writes each
package's licence text into one file the image ships.

It reads installed package metadata only, so it never reaches the network.
Standard library only, except ``packaging`` for the runtime closure.
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

# Families a shipped dependency may not carry.
BLOCKED = frozenset({"gpl", "agpl", "sspl", "commons-clause"})
# Copied or bundled code may not carry these either.
COPYLEFT = BLOCKED | {"lgpl"}

WORDS = {
    "gpl": "GPL",
    "agpl": "AGPL",
    "lgpl": "LGPL",
    "sspl": "SSPL",
    "commons-clause": "Commons Clause",
}

# Packages whose metadata names no licence. Each entry was checked by hand
# against the upstream licence file before it was added.
REVIEWED: dict[str, str] = {
    # https://github.com/coleifer/peewee/blob/master/LICENSE (MIT). Its sdist
    # build writes no License field or classifier.
    "peewee": "MIT",
}

_FAMILY_PATTERNS = {
    "agpl": re.compile(r"\bAGPL|(?i:affero general public)"),
    "lgpl": re.compile(r"\bLGPL|(?i:lesser general public|library general public)"),
    "gpl": re.compile(r"\bGPL|(?i:gnu general public)"),
    "sspl": re.compile(r"\bSSPL|(?i:server side public license)"),
    "commons-clause": re.compile(r"(?i:commons[ -]clause)"),
}

# A licence header inside source code, as opposed to a word in passing.
_HEADER = re.compile(
    r"SPDX-License-Identifier:.*\b(?:L|A)?GPL"
    r"|(?i:gnu (?:lesser |library |affero )?general public license)"
    r"|(?i:server side public license)"
    r"|(?i:commons[ -]clause)"
)

_LICENCE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice|authors)")
_SPDX_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+\-:]*$")
_SCAN_LIMIT = 2_000_000


def families(text: str) -> frozenset[str]:
    """The licence families a licence name, SPDX expression or text names.

    An SPDX ``OR`` takes the least restrictive choice and ``AND`` takes all
    of them. Free text names every family it mentions, except that LGPL and
    AGPL texts quote the GPL by name, so the GPL is dropped next to them.
    """
    try:
        return _spdx(text)
    except ValueError:
        return _free_text(text)


def _free_text(text: str) -> frozenset[str]:
    found = {name for name, pattern in _FAMILY_PATTERNS.items() if pattern.search(text)}
    if found & {"lgpl", "agpl"}:
        found.discard("gpl")
    return frozenset(found)


def _least(options: list[frozenset[str]]) -> frozenset[str]:
    return min(options, key=lambda s: (len(s & BLOCKED), len(s)))


def _spdx(text: str) -> frozenset[str]:
    tokens = re.findall(r"\(|\)|[^\s()]+", text)
    if not tokens:
        raise ValueError("empty")
    position = 0

    def peek() -> str | None:
        return tokens[position] if position < len(tokens) else None

    def take() -> str:
        nonlocal position
        token = tokens[position]
        position += 1
        return token

    def expression() -> frozenset[str]:
        options = [conjunction()]
        while peek() == "OR":
            take()
            options.append(conjunction())
        return _least(options)

    def conjunction() -> frozenset[str]:
        found = term()
        while peek() == "AND":
            take()
            found = found | term()
        return found

    def term() -> frozenset[str]:
        token = peek()
        if token is None:
            raise ValueError("expression ends early")
        if token == "(":
            take()
            found = expression()
            if peek() != ")":
                raise ValueError("unclosed bracket")
            take()
            return found
        if token in {")", "AND", "OR", "WITH"} or not _SPDX_ID.match(token):
            raise ValueError(f"not an SPDX id: {token}")
        found = _free_text(take())
        if peek() == "WITH":
            take()
            exception = peek()
            if exception is None or not _SPDX_ID.match(exception):
                raise ValueError("WITH needs an exception id")
            take()
        return found

    found = expression()
    if peek() is not None:
        raise ValueError("text after the expression")
    return found


# ---- packages -----------------------------------------------------------------


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    dist: md.Distribution


@dataclass(frozen=True)
class Licence:
    licence: str | None
    families: frozenset[str]
    reviewed: bool = False


def distributions(path: list[str] | None = None) -> list[Package]:
    """Installed packages, by canonical name. ``path`` defaults to ``sys.path``."""
    found: dict[str, Package] = {}
    source = md.distributions(path=path) if path is not None else md.distributions()
    for dist in source:
        raw = dist.metadata["Name"]
        if not raw:
            continue
        name = canonical(raw)
        found.setdefault(name, Package(name, dist.version, dist))
    return [found[name] for name in sorted(found)]


def _usable(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return None if not value or value.upper() == "UNKNOWN" else value


def licence_of(package: Package) -> Licence:
    """The licence a package declares: its SPDX expression, else its licence
    classifiers (several are alternatives), else a short License field."""
    meta = package.dist.metadata
    expression = _usable(meta.get("License-Expression"))
    if expression:
        return Licence(expression, families(expression))
    classifiers = [
        c.split("::")[-1].strip()
        for c in meta.get_all("Classifier") or []
        if c.startswith("License ::") and c.count("::") >= 2
    ]
    classifiers = [c for c in classifiers if c not in {"OSI Approved", "Other/Proprietary License"}]
    if classifiers:
        return Licence(" OR ".join(classifiers), _least([families(c) for c in classifiers]))
    text = _usable(meta.get("License"))
    if text:
        first = text.splitlines()[0].strip()
        shown = first if len(first) <= 80 else first[:77] + "..."
        return Licence(shown, _free_text(text) if len(text) > 200 else families(text))
    if package.name in REVIEWED:
        reviewed = REVIEWED[package.name]
        return Licence(reviewed, families(reviewed), reviewed=True)
    return Licence(None, frozenset())


def shipped(packages: list[Package], project: str) -> list[Package]:
    """The packages ``project`` needs at run time: its requirements without
    its own extras, followed through every dependency with the extras each
    one asks for. Dev tools are not reached, so they are not checked."""
    from packaging.requirements import Requirement

    by_name = {p.name: p for p in packages}
    root = canonical(project)
    if root not in by_name:
        raise LookupError(f"{project} is not installed, run `uv sync` first")
    seen: set[tuple[str, frozenset[str]]] = set()
    todo: list[tuple[str, frozenset[str]]] = [(root, frozenset())]
    while todo:
        name, extras = todo.pop()
        if (name, extras) in seen or name not in by_name:
            continue
        seen.add((name, extras))
        for line in by_name[name].dist.requires or []:
            requirement = Requirement(line)
            marker = requirement.marker
            choices = sorted(extras) or [""]
            if marker is not None and not any(marker.evaluate({"extra": e}) for e in choices):
                continue
            todo.append((canonical(requirement.name), frozenset(requirement.extras)))
    names = {name for name, _ in seen} - {root}
    return [by_name[name] for name in sorted(names)]


def installed(packages: list[Package], project: str) -> list[Package]:
    """Every installed package except ``project`` itself (the image's venv)."""
    root = canonical(project)
    return [p for p in packages if p.name != root]


def _say(found: frozenset[str]) -> str:
    return ", ".join(WORDS[f] for f in sorted(found))


def check_packages(packages: Iterable[Package]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    for package in packages:
        found = licence_of(package)
        label = f"{package.name} {package.version}"
        if found.licence is None:
            errors.append(
                f"{label} names no licence. Check its upstream licence file and add it to "
                "REVIEWED in tools/licence_check.py with the link you checked."
            )
        elif found.families & BLOCKED:
            errors.append(
                f"{label} is under {found.licence} ({_say(found.families & BLOCKED)}), "
                "which may not ship with Stonks (docs/design/open-source-adopt-or-build.md)."
            )
        elif "lgpl" in found.families:
            notes.append(
                f"{label} is under {found.licence}. Use it unchanged and never copy its code."
            )
    return errors, notes


def check_npm(lock_path: Path) -> list[str]:
    """Console packages that ship: every package in the lock but dev tools."""
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    for key, entry in sorted(lock.get("packages", {}).items()):
        if not key or entry.get("dev") or entry.get("devOptional"):
            continue
        name = key.rsplit("node_modules/", 1)[-1]
        label = f"{name} {entry.get('version', '?')}"
        licence = entry.get("license")
        if isinstance(licence, dict):
            licence = licence.get("type")
        if not isinstance(licence, str) or not licence.strip():
            errors.append(f"console package {label} names no licence in web/package-lock.json.")
            continue
        found = families(licence) & COPYLEFT
        if found:
            errors.append(
                f"console package {label} is under {licence} ({_say(found)}). The build "
                "bundles it into our own files, so it may not ship."
            )
    return errors


# ---- source and third_party ---------------------------------------------------


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    text: str
    families: frozenset[str]


def _files(roots: Iterable[Path]) -> Iterator[Path]:
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                yield path


def scan_source(roots: Iterable[Path]) -> list[Finding]:
    """Licence headers of copyleft code inside our own source folders."""
    findings: list[Finding] = []
    for path in _files(roots):
        if path.stat().st_size > _SCAN_LIMIT:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if _HEADER.search(line):
                found = _free_text(line) & COPYLEFT
                if found:
                    findings.append(Finding(str(path), number, line.strip()[:120], found))
    return findings


_LICENCE_NAMES = ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING")
_NAMED_PATH = re.compile(r"`((?:src|web|config|tests)/[^`\s]+)`")


def check_third_party(root: Path) -> list[str]:
    """Each ``third_party/<project>/`` folder has a permissive LICENSE and a
    README.md whose backticked paths all exist."""
    folder = root / "third_party"
    if not folder.is_dir():
        return []
    problems: list[str] = []
    for project in sorted(p for p in folder.iterdir() if p.is_dir()):
        where = f"third_party/{project.name}"
        licence = next((project / n for n in _LICENCE_NAMES if (project / n).is_file()), None)
        if licence is None:
            problems.append(f"{where} has no LICENSE file with the upstream licence text.")
        else:
            found = _free_text(licence.read_text(encoding="utf-8")) & COPYLEFT
            if found:
                problems.append(
                    f"{where}/{licence.name} is a {_say(found)} licence. "
                    "Code under it may never be copied into Stonks."
                )
        readme = project / "README.md"
        if not readme.is_file():
            problems.append(f"{where} has no README.md naming the files ported from it.")
            continue
        for named in _NAMED_PATH.findall(readme.read_text(encoding="utf-8")):
            if not (root / named).exists():
                problems.append(f"{where}/README.md names {named}, which does not exist.")
    return problems


# ---- notices -------------------------------------------------------------------


def _licence_files(package: Package) -> list[tuple[str, str]]:
    texts: list[tuple[str, str]] = []
    for file in sorted(package.dist.files or [], key=str):
        if not file.parts or not file.parts[0].endswith(".dist-info"):
            continue
        if not _LICENCE_FILE.match(file.name):
            continue
        try:
            text = Path(str(file.locate())).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        texts.append((file.name, text.strip()))
    return texts


def render_notices(packages: Iterable[Package]) -> str:
    rule = "=" * 78
    parts = [
        "Third-party licences of the Python packages in this image, one block per "
        "package in name order, with the licence files each package ships. "
        "THIRD_PARTY_NOTICES.md says what else ships and where its notices are."
    ]
    for package in sorted(packages, key=lambda p: p.name):
        found = licence_of(package)
        block = [rule, f"{package.name} {package.version}", f"Licence: {found.licence}", rule]
        files = _licence_files(package)
        if not files:
            block.append("This package ships no licence file. Its licence is named above.")
        for name, text in files:
            block += [f"--- {name} ---", text]
        parts.append("\n".join(block))
    return "\n\n".join(parts) + "\n"


# ---- entry point ---------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--project", default="stonks")
    parser.add_argument(
        "--installed",
        action="store_true",
        help="check every installed package but the project (the image's venv), "
        "and skip the source, console and third_party checks",
    )
    parser.add_argument("--path", action="append", help="where to look for packages")
    parser.add_argument("--notices", type=Path, help="write the licence texts here")
    args = parser.parse_args(argv)

    errors: list[str] = []
    packages = distributions(args.path)
    if args.installed:
        chosen = installed(packages, args.project)
    else:
        try:
            chosen = shipped(packages, args.project)
        except LookupError as exc:
            print(f"::error::{exc}")
            return 1
    package_errors, notes = check_packages(chosen)
    errors += package_errors
    if not args.installed:
        lock = args.root / "web" / "package-lock.json"
        if lock.is_file():
            errors += check_npm(lock)
        for finding in scan_source([args.root / "src", args.root / "web" / "src"]):
            errors.append(
                f"{finding.path}:{finding.line} carries a {_say(finding.families)} header "
                f"({finding.text}). Copied copyleft code may not live in our source."
            )
        errors += check_third_party(args.root)
    if args.notices is not None:
        args.notices.write_text(render_notices(chosen), encoding="utf-8")
    for note in notes:
        print(f"::notice::{note}")
    for error in errors:
        print(f"::error::{error}")
    print(
        f"licences: {len(chosen)} package(s) checked, {len(errors)} error(s), {len(notes)} note(s)"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
