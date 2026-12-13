"""The freshness pills pass WCAG AA in both themes (REQ-DATA-SURF-13).

Fresh, Stale and Old use the console's ``--up``, ``--warn`` and ``--down``
text on their soft fills. The numbers come from ``_tokens.scss`` itself, so a
new palette cannot drop below 4.5 to 1 unseen."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TOKENS = Path(__file__).resolve().parents[2] / "web" / "src" / "styles" / "_tokens.scss"
AA_TEXT = 4.5

RGB = tuple[float, float, float]


def _palettes() -> list[dict[str, str]]:
    """Every block of tokens that sets the page colour: light, then dark."""
    blocks, current = [], None
    for line in TOKENS.read_text(encoding="utf-8").splitlines():
        found = re.match(r"\s*--([\w-]+):\s*([^;]+);", line)
        if not found:
            continue
        if found[1] == "bg":
            current = {}
            blocks.append(current)
        if current is not None:
            current.setdefault(found[1], found[2].strip())
    return blocks


def _colour(value: str, under: RGB) -> RGB:
    if value.startswith("#"):
        return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]
    r, g, b, alpha = (float(n) for n in re.findall(r"[\d.]+", value))
    alpha /= 100
    return tuple(c * alpha + u * (1 - alpha) for c, u in zip((r, g, b), under, strict=True))  # type: ignore[return-value]


def _luminance(colour: RGB) -> float:
    parts = [c / 255 for c in colour]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: RGB, b: RGB) -> float:
    light, dark = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_both_themes_are_read():
    assert len(_palettes()) >= 2


@pytest.mark.parametrize("tone", ["up", "warn", "down"])
@pytest.mark.parametrize("surface", ["bg", "raise", "sunk"])
def test_freshness_pill_text_passes_aa(tone: str, surface: str):
    for palette in _palettes():
        under = _colour(palette[surface], (0, 0, 0))
        fill = _colour(palette[f"{tone}-soft"], under)
        ratio = _contrast(_colour(palette[tone], under), fill)
        assert ratio >= AA_TEXT, f"{tone} on {tone}-soft over {surface}: {ratio:.2f}"
