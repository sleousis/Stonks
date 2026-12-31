"""Files the console serves as they are (``web/public``).

The fonts keep for a year under their name (``api/static.py``),
so a font that changes gets a new file name, or people keep the old one."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.robotparser import RobotFileParser

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "web" / "public" / "fonts"

#: File name -> the start of its sha256. Never change the value of a name that
#: is already here: give the changed font a new name (``archivo-text-latin-2``)
#: in web/scripts/brand-fonts.py, use it everywhere, and add its row.
KNOWN = {
    "archivo-condensed-latin-ext.woff2": "0583c99a9ace28e4",
    "archivo-condensed-latin.woff2": "905ddd8395f94e26",
    "archivo-expanded-latin-ext.woff2": "1115317467389f55",
    "archivo-expanded-latin.woff2": "7dc7e400befffa28",
    "archivo-text-latin-ext.woff2": "2cdc75a9f7d79f0b",
    "archivo-text-latin.woff2": "0fabd056b7043e2b",
    "martian-mono-latin-ext.woff2": "091133a6dc3aede9",
    "martian-mono-latin.woff2": "a315fb2dade065bc",
}


def test_a_changed_font_has_a_new_file_name():
    now = {f.name: hashlib.sha256(f.read_bytes()).hexdigest()[:16] for f in FONTS.glob("*.woff2")}
    changed = sorted(n for n, digest in now.items() if KNOWN.get(n, digest) != digest)
    assert not changed, f"give these fonts a new file name, browsers keep the old: {changed}"
    assert sorted(now) == sorted(KNOWN), "add the new font's row to KNOWN, drop a removed one's"


def test_the_console_asks_only_for_fonts_it_has():
    asked = set()
    for page in ("index.html", "styles.scss"):
        text = (ROOT / "web" / "src" / page).read_text(encoding="utf-8")
        asked |= set(re.findall(r"fonts/([\w-]+\.woff2)", text))
    assert asked == set(KNOWN)


def test_robots_txt_is_real_and_blocks_nothing():
    """Without the file the server answers with the console page, which is no
    robots.txt. The console files hold no private data: every private read
    needs a sign-in, so nothing is hidden here."""
    lines = (ROOT / "web" / "public" / "robots.txt").read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    assert rules == ["User-agent: *", "Disallow:"]
    parser = RobotFileParser()
    parser.parse(lines)
    assert all(parser.can_fetch("Googlebot", path) for path in ("/", "/landing", "/orders"))
