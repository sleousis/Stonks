"""Write the sample tour to a folder: English at the top, Greek under
``el/``, the brand fonts under ``fonts/`` with their licences. The output
depends only on ``as_of`` and the font files, so two builds match byte
for byte."""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

from stonks.tour.render import FONT_FACES, PAGES, font_css, render_page
from stonks.tour.sample import build_sample
from stonks.tour.words import Lang

__all__ = ["DEFAULT_FONTS_DIR", "TOUR_PAGES", "build_tour"]

#: The page files, the same in each language.
TOUR_PAGES: tuple[str, ...] = tuple(file for file, _ in PAGES)
#: The console's self-hosted faces, in a source checkout.
DEFAULT_FONTS_DIR = Path(__file__).resolve().parents[3] / "web" / "public" / "fonts"
_LICENCES = ("ARCHIVO-OFL.txt", "MARTIAN-MONO-OFL.txt")
_LANGS: tuple[tuple[Lang, str], ...] = (("en", ""), ("el", "el"))


def build_tour(out: Path, *, as_of: date, fonts_dir: Path | None = None) -> list[Path]:
    """Write the tour into ``out`` and return the files written.

    ``out`` must be missing or empty, so a build never mixes with or
    overwrites other files. Without the font files the pages use the
    system faces and still work."""
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} is not empty; give an empty or new folder")
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    source = DEFAULT_FONTS_DIR if fonts_dir is None else Path(fonts_dir)
    fonts = [file for _, file, _ in FONT_FACES if (source / file).is_file()]
    if fonts:
        (out / "fonts").mkdir()
        for file in (*fonts, *_LICENCES):
            if (source / file).is_file():
                shutil.copyfile(source / file, out / "fonts" / file)
                written.append(out / "fonts" / file)

    sample = build_sample(as_of)
    for lang, sub in _LANGS:
        folder = out / sub if sub else out
        folder.mkdir(exist_ok=True)
        css = font_css(fonts, "../" if sub else "")
        for file in TOUR_PAGES:
            path = folder / file
            path.write_bytes(render_page(lang, file, sample, css).encode("utf-8"))
            written.append(path)
    return written
