"""Measurements of the console's frame: the session rail, the day spine,
and what forced colours leave of a chosen item. Each returns the
problems it found, so a sweep can look at every width before it fails.
``test_frame_fit.py`` and ``test_forced_colors.py`` prove them on planted faults.
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import Page

#: Room for a stamp and the start of a name (REQ-UX-SHELL-18).
PICKER_PX = 120

_RAIL = """() => {
  const rail = document.querySelector('app-session-strip .rail');
  if (!rail) return null;
  const wide = document.documentElement.clientWidth;
  const shown = (e) => e.checkVisibility({ visibilityProperty: true })
    && e.getBoundingClientRect().width > 1;
  const name = (e) => `${e.localName}.${[...e.classList].join('.')} "${e.innerText.trim().replace(/\\s+/g, ' ').slice(0, 40)}"`;
  const items = [...rail.children]
    .map((e) => (e.matches('.pick') ? (e.querySelector('.picker') ?? e) : e))
    .filter((e) => shown(e) && !e.matches('.gap, .hold'));
  // What a person sees of an item: its box and any text that runs out of it.
  const ink = (e) => {
    const b = e.getBoundingClientRect();
    const out = { left: b.left, right: b.right, top: b.top, bottom: b.bottom };
    const walk = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    for (let t = walk.nextNode(); t; t = walk.nextNode()) {
      if (!t.data.trim() || !shown(t.parentElement) || t.parentElement.closest('.visually-hidden, select')) continue;
      let clipped = false;
      for (let p = t.parentElement; p && p !== rail; p = p.parentElement)
        if (getComputedStyle(p).overflowX !== 'visible') clipped = true;
      if (clipped) continue;
      const r = document.createRange();
      r.selectNodeContents(t);
      for (const c of r.getClientRects()) {
        out.left = Math.min(out.left, c.left);
        out.right = Math.max(out.right, c.right);
      }
    }
    return out;
  };
  const boxes = items.map((e) => [name(e), ink(e)]);
  const problems = [];
  for (const [n, b] of boxes) {
    const over = Math.max(b.right - wide, -b.left);
    if (over > 0.5) problems.push(`${n} is ${Math.round(over)} px off the screen`);
  }
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const [a, b] = [boxes[i][1], boxes[j][1]];
    const x = Math.min(a.right, b.right) - Math.max(a.left, b.left);
    const y = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    if (x > 0.5 && y > 0.5) problems.push(`${boxes[i][0]} and ${boxes[j][0]} share ${Math.round(x)} px`);
  }
  const stop = rail.querySelector('.stop');
  if (stop && shown(stop)) {
    const b = stop.getBoundingClientRect();
    for (const x of [b.left + 3, b.right - 3]) {
      if (!stop.contains(document.elementFromPoint(x, b.top + b.height / 2)))
        problems.push(`Stop trading cannot be pressed at ${Math.round(x)} px`);
    }
  }
  const labels = [...rail.querySelectorAll('app-day-spine .label')].filter(shown);
  let spine = 0;
  for (let i = 0; i < labels.length; i++) for (let j = i + 1; j < labels.length; j++) {
    const [a, b] = [labels[i].getBoundingClientRect(), labels[j].getBoundingClientRect()];
    spine = Math.max(spine, Math.min(a.right, b.right) - Math.max(a.left, b.left));
  }
  if (spine > 0.5) problems.push(`two spine labels share ${Math.round(spine)} px`);
  const picker = rail.querySelector('.picker');
  return {
    problems,
    overflow: Math.max(0, ...boxes.map(([, b]) => Math.round(b.right - wide))),
    picker: picker ? Math.round(picker.getBoundingClientRect().width) : null,
    spine: Math.max(0, Math.round(spine)),
    labels: labels.map((l) => l.innerText),
    items: boxes.map(([n]) => n),
  };
}"""


def rail(page: Page) -> dict[str, Any]:
    """The rail's figures: what runs off the screen or over a neighbour, the
    picker's width and the spine labels that show."""
    found = page.evaluate(_RAIL)
    assert found, "no session rail on this page"
    if found["picker"] is not None and found["picker"] < PICKER_PX:
        found["problems"].append(f"the portfolio picker is {found['picker']} px wide")
    return found


# What an item looks like: every colour, line and mark it and its parts draw.
_SAME = """() => {
  const seen = (e) => e.checkVisibility({ visibilityProperty: true })
    && e.getBoundingClientRect().width > 1 && !e.closest('[inert]');
  const look = (e) => {
    const s = getComputedStyle(e);
    const mark = (p) => { const m = getComputedStyle(e, p); return m.content === 'none' ? ''
      : [m.backgroundColor, m.borderTopColor, m.width].join(); };
    return [s.color, s.backgroundColor, s.borderTopColor, s.borderTopWidth, s.borderBottomColor, s.borderBottomWidth,
      s.outlineStyle, s.textDecorationLine, s.transform, mark('::before'), mark('::after')].join('|');
  };
  const whole = (e) => [look(e), ...[...e.querySelectorAll('.track, .thumb, .knob')].map(look)].join('/');
  const on = '[aria-selected=true], [aria-checked=true], [aria-pressed=true],'
    + ' [aria-current]:not([aria-current=false])';
  const groups = '[role=tablist], [role=radiogroup], [role=group], [role=menu], [role=listbox], fieldset, nav, ul, ol';
  const out = new Set();
  let compared = 0;
  for (const e of document.querySelectorAll(on)) {
    if (!seen(e)) continue;
    const role = e.getAttribute('role');
    const box = role === 'switch' ? document : (e.closest(groups) ?? e.parentElement);
    const other = [...box.querySelectorAll(e.localName)].find((o) => o !== e && seen(o)
      && o.getAttribute('role') === role && !o.matches(on)
      && (role === 'switch' || o.classList[0] === e.classList[0]));
    if (!other) continue;
    compared += 1;
    if (whole(e) === whole(other))
      out.add(`"${(e.innerText || e.getAttribute('aria-label') || '').trim().slice(0, 40)}" looks as`
        + ` "${(other.innerText || '').trim().slice(0, 40)}" in ${box.className || box.localName}`);
  }
  return { compared, same: [...out] };
}"""


def chosen_items(page: Page) -> tuple[int, list[str]]:
    """How many current, selected, checked or pressed items have a plain
    neighbour of the same kind, and which of them look just like it."""
    found = page.evaluate(_SAME)
    return found["compared"], found["same"]
