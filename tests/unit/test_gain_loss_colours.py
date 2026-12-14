"""The gain and loss colours stay apart under red-green colour blindness
(REQ-UX-DS-8).

``--up`` and ``--down`` come from ``_tokens.scss`` itself, are seen through
the severe protanopia and deuteranopia models of Machado, Oliveira and
Fernandes (2009), and must keep a clear CIELAB distance in both themes. The
sign next to each figure says the same in text."""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

TOKENS = Path(__file__).resolve().parents[2] / "web" / "src" / "styles" / "_tokens.scss"
#: CIE76: about 2.3 is just noticeable, 10 is seen at a glance.
SEEN_AT_A_GLANCE = 10.0

VISION = {
    "protanopia": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "deuteranopia": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
}


def _tokens(name: str) -> list[str]:
    """The token's hex value per theme: light, then dark."""
    text = TOKENS.read_text(encoding="utf-8")
    return re.findall(rf"^\s*--{name}:\s*(#[0-9a-fA-F]{{6}});", text, flags=re.M)


def _linear(colour: str) -> list[float]:
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]


def _seen(colour: str, vision: str) -> list[float]:
    rgb = _linear(colour)
    return [
        min(1.0, max(0.0, sum(k * c for k, c in zip(row, rgb, strict=True))))
        for row in VISION[vision]
    ]


def _lab(rgb: list[float]) -> tuple[float, float, float]:
    r, g, b = rgb
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    fx, fy, fz = (t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116 for t in (x, y, z))
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _distance(a: str, b: str, vision: str) -> float:
    return math.dist(_lab(_seen(a, vision)), _lab(_seen(b, vision)))


def test_both_themes_set_the_pair():
    assert len(_tokens("up")) == len(_tokens("down")) == 2


@pytest.mark.parametrize("vision", sorted(VISION))
@pytest.mark.parametrize("theme", [0, 1], ids=["light", "dark"])
def test_gain_and_loss_stay_apart(vision: str, theme: int):
    up, down = _tokens("up")[theme], _tokens("down")[theme]
    assert _distance(up, down, vision) >= SEEN_AT_A_GLANCE


def test_the_check_catches_a_pair_that_looks_alike():
    """A red and a green of the same lightness for a protanope."""
    assert _distance("#7a6a00", "#8a6600", "protanopia") < SEEN_AT_A_GLANCE
