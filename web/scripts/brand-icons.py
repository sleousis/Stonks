"""Render the PWA and Apple touch icons from the Ticket (owner decision,
2026-12-05: logo-ticket-icon.svg, the Ticket in #4f61ff on ink).

Run from the repo root with the project's Python (Playwright's Chromium):

    uv run python web/scripts/brand-icons.py

Writes web/public/icons: icon-192 and icon-512 (rounded ink tile, clear
corners), icon-maskable-192 and -512 (full-bleed ink, the mark inside the
40% safe circle) and apple-touch-icon (180, full-bleed: iOS rounds it).
"""

# ruff: noqa: T201 (a build script: it reports what it wrote)

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parents[1] / "public" / "icons"

TICKET = (
    "M5 7H27A3 3 0 0 1 30 10V13A3 3 0 0 0 30 19V22A3 3 0 0 1 27 25H5A3 3 0 0 1 2 22V19"
    "A3 3 0 0 0 2 13V10A3 3 0 0 1 5 7Z"
)
LINE = "M7.5 20 12.5 15 16.5 18.5 24.5 11"
INK = "#0e1116"
MARK = "#4f61ff"


def icon_svg(size: int, *, rounded: bool, mark_scale: float) -> str:
    """The icon on a 180 grid: an ink tile and the masked ticket, centred."""
    s = 4.25 * mark_scale
    offset = 90 - 16 * s
    tile = f'<rect width="180" height="180" rx="{40 if rounded else 0}" fill="{INK}"/>'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 180" width="{size}"'
        f' height="{size}">{tile}<g transform="translate({offset} {offset}) scale({s})">'
        '<mask id="i" maskUnits="userSpaceOnUse" x="0" y="0" width="32" height="32">'
        '<rect width="32" height="32" fill="#fff"/>'
        f'<path d="{LINE}" fill="none" stroke="#000" stroke-linecap="round"'
        ' stroke-linejoin="round" stroke-width="3"/></mask>'
        f'<path d="{TICKET}" fill="{MARK}" mask="url(#i)"/></g></svg>'
    )


ICONS = {
    "icon-192.png": (192, True, 1.0),
    "icon-512.png": (512, True, 1.0),
    # Maskable: the platform crops to any shape inside the centre 80%.
    "icon-maskable-192.png": (192, False, 0.86),
    "icon-maskable-512.png": (512, False, 0.86),
    "apple-touch-icon.png": (180, False, 1.0),
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(device_scale_factor=1)
        for name, (size, rounded, scale) in ICONS.items():
            page.set_viewport_size({"width": size, "height": size})
            page.set_content(
                "<style>html,body{margin:0;background:transparent}svg{display:block}</style>"
                + icon_svg(size, rounded=rounded, mark_scale=scale)
            )
            page.locator("svg").screenshot(path=str(OUT / name), omit_background=True)
            print(name, size)
        browser.close()


if __name__ == "__main__":
    main()
