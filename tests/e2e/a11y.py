"""Accessibility measurements the browser gates share (WCAG 2.2 AA).

Each function reads one open page and returns the problems it found as plain
sentences, so a gate can collect every page before it fails.

- :data:`AXE_OPTIONS`: the rule tags every axe run uses.
- :func:`small_targets`: controls below the size a finger or a mouse needs.
- :func:`sideways_scroll`: the page is wider than the screen.
- :func:`keyboard_walk`: the whole page by Tab alone.
- :func:`silent_charts`: drawings a screen reader gets nothing from.
- :func:`colour_only`: gains and losses told by colour alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import Page

#: WCAG 2.0, 2.1 and 2.2 at levels A and AA, plus axe's own best practices,
#: which its default run includes. ``target-size`` is off in axe unless a run
#: names it, so it is named here (REQ-UX-A11Y-2, REQ-QUAL-A11Y-2).
AXE_TAGS = ("wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice")
AXE_OPTIONS: dict[str, Any] = {
    "runOnly": {"type": "tag", "values": list(AXE_TAGS)},
    "rules": {"target-size": {"enabled": True}},
}

#: Phones and coarse pointers, and everything else (REQ-UX-PHONE-4).
TOUCH_PX = 44
MOUSE_PX = 24

#: Everything a person can press or type in.
_CONTROLS = (
    "a[href], button, input:not([type=hidden]), select, textarea, summary,"
    " [role=button], [role=link], [role=checkbox], [role=switch], [role=radio], [role=tab],"
    " [role=menuitem], [role=option], [tabindex='0'][role]"
)

_SMALL_TARGETS = """([selector, min]) => {
  const shown = (e) => e.checkVisibility({ visibilityProperty: true, opacityProperty: true })
    && !e.closest('[inert], [aria-hidden=true], dialog:not([open])');
  // WCAG 2.5.8, Inline: a link inside a sentence takes the line's height.
  const inline = (e) => {
    if (e.tagName !== 'A' || getComputedStyle(e).display !== 'inline') return false;
    const own = e.textContent.trim().length;
    return (e.parentElement?.textContent ?? '').trim().length > own + 1;
  };
  // A press on a checkbox's or a radio's label is a press on it.
  const hits = (e, el) => !!el && (e === el || e.contains(el)
    || [...(e.labels ?? [])].some((l) => l === el || l.contains(el)));
  const union = (boxes) => {
    const x = Math.min(...boxes.map((b) => b.left)), y = Math.min(...boxes.map((b) => b.top));
    return { left: x, top: y, width: Math.max(...boxes.map((b) => b.right)) - x,
      height: Math.max(...boxes.map((b) => b.bottom)) - y };
  };
  const out = [];
  for (const e of document.querySelectorAll(selector)) {
    if (!shown(e) || inline(e)) continue;
    const choice = e.matches('input[type=checkbox], input[type=radio], input[type=file]');
    const parts = [e, ...(choice ? [...(e.labels ?? [])] : [])]
      .map((p) => p.getBoundingClientRect()).filter((b) => b.width > 1 && b.height > 1);
    // Only for screen readers until it has focus (the skip link, a field its label stands for).
    if (!parts.length) continue;
    let box = union(parts);
    if (box.width >= min - 0.5 && box.height >= min - 0.5) continue;
    // The press area can be larger than the box (a ::before around a small
    // pill): ask the page what a finger at the edges would hit.
    e.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    box = union([e, ...(choice ? [...(e.labels ?? [])] : [])]
      .map((p) => p.getBoundingClientRect()).filter((b) => b.width > 1 && b.height > 1));
    const cx = box.left + box.width / 2, cy = box.top + box.height / 2, r = min / 2 - 1;
    const wide = box.width >= min - 0.5
      || [[-r, 0], [r, 0]].every(([x, y]) => hits(e, document.elementFromPoint(cx + x, cy + y)));
    const tall = box.height >= min - 0.5
      || [[0, -r], [0, r]].every(([x, y]) => hits(e, document.elementFromPoint(cx + x, cy + y)));
    if (wide && tall) continue;
    const name = (e.getAttribute('aria-label') || e.textContent || e.id || '').trim();
    const where = e.closest('[class]:not(a, button, input)')?.className ?? '';
    out.push(`${e.tagName.toLowerCase()}.${String(e.className).trim().replaceAll(/\\s+/g, '.')}`
      + ` "${name.replaceAll(/\\s+/g, ' ').slice(0, 40)}" ${Math.round(box.width)}x${Math.round(box.height)}`
      + ` in ${e.parentElement?.closest('[class], app-root > *')?.tagName.toLowerCase()}.${String(where).slice(0, 40)}`);
  }
  window.scrollTo(0, 0);
  return [...new Set(out)];
}"""


def small_targets(page: Page, minimum: int) -> list[str]:
    """Controls whose press area is under ``minimum`` px in either direction."""
    return [
        f"under {minimum}px: {found}"
        for found in page.evaluate(_SMALL_TARGETS, [_CONTROLS, minimum])
    ]


def sideways_scroll(page: Page) -> list[str]:
    """The page itself scrolls sideways. Wide content may scroll in its own box."""
    scroll, client, widest = page.evaluate(
        """() => {
          const root = document.documentElement;
          const boxed = (e) => {
            for (let p = e.parentElement; p && p !== document.body; p = p.parentElement)
              if (getComputedStyle(p).overflowX !== 'visible') return true;
            return false;
          };
          const wide = root.scrollWidth <= root.clientWidth ? [] :
            [...document.body.querySelectorAll('*')]
              .filter((e) => e.getBoundingClientRect().right > root.clientWidth + 1 && !boxed(e))
              .slice(-3).map((e) => `${e.tagName.toLowerCase()}.${e.className}`);
          return [root.scrollWidth, root.clientWidth, wide];
        }"""
    )
    return [f"scrolls sideways ({scroll}px in {client}px): {widest}"] if scroll > client else []


# ---- the keyboard walk ------------------------------------------------------

#: Every control Tab must reach. Arrow keys move inside a radio group, so one
#: stop per group is enough. Items with tabindex -1 belong to a widget that
#: moves focus itself (tabs, menus, lists). ``look`` reads what a focus ring
#: changes, on the control, its label, its box and its marks, so a ring is a
#: difference from the same control without focus.
_WALK_SETUP = """async () => {
  const all = [...document.querySelectorAll(
    'a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex], [contenteditable=true]')];
  const groups = new Set();
  const want = all.filter((e) => {
    if (e.tabIndex < 0 || e.disabled || e.closest('[inert], dialog:not([open]), fieldset:disabled')) return false;
    if (!e.checkVisibility({ visibilityProperty: true, contentVisibilityAuto: false })) return false;
    if (e.type === 'radio' && e.name) {
      const key = `${e.form ? [...document.forms].indexOf(e.form) : ''}/${e.name}`;
      if (groups.has(key)) return false;
      groups.add(key);
    }
    return true;
  });
  const style = (n, pseudo) => {
    const s = getComputedStyle(n, pseudo);
    return [s.outlineStyle === 'none' ? '' : `${s.outlineStyle} ${s.outlineWidth} ${s.outlineColor}`,
      s.boxShadow, s.borderColor, s.backgroundColor, s.textDecorationLine].join('|');
  };
  const look = (e) => [e, ...(e.labels ?? []), e.parentElement, e.parentElement?.parentElement, e.nextElementSibling]
    .filter(Boolean).map((n) => style(n)).concat(style(e, '::before'), style(e, '::after')).join('/');
  const name = (e) => `${e.tagName.toLowerCase()} "${(e.getAttribute('aria-label') || e.textContent
    || e.id || e.getAttribute('name') || '').trim().replaceAll(/\\s+/g, ' ').slice(0, 40)}"`;
  // Start Tab at the very top, wherever the page put focus.
  document.activeElement?.blur?.();
  // A ring the page draws itself (a class on the box) goes a frame later, and
  // the look at rest must not have it.
  for (let i = 0; i < 3; i += 1) await new Promise(requestAnimationFrame);
  const still = new Map(all.map((e) => [e, look(e)]));
  const top = document.createElement('span');
  top.tabIndex = -1;
  document.body.prepend(top);
  top.focus();
  window.scrollTo(0, 0);
  window.__walk = { want, seen: new Set(), last: null, repeats: 0, still, look, name, top };
  return [want.length, all.filter((e) => e.tabIndex > 0).map(name)];
}"""

_WALK_STEP = """async () => {
  const w = window.__walk, e = document.activeElement;
  if (!e || e === document.body || e === w.top) return { end: true };
  const label = w.name(e);
  if (e === w.last) {
    // A date or time field has a stop for each part and one for its picker.
    w.repeats += 1;
    const parts = ['date', 'time', 'datetime-local', 'month', 'week'].includes(e.type) ? 8 : 0;
    return w.repeats > parts ? { label, stuck: true } : { label, same: true };
  }
  w.repeats = 0;
  if (w.seen.has(e)) return { end: true, label };
  const back = !!w.last?.isConnected
    && !!(w.last.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_PRECEDING);
  w.seen.add(e);
  w.last = e;
  const ringed = () => !w.still.has(e) || w.look(e) !== w.still.get(e);
  // Not entirely hidden (2.4.11): some point of it is on screen and on top.
  const boxes = () => [e, ...(e.labels ?? [])].map((n) => n.getBoundingClientRect())
    .filter((b) => b.width > 1 && b.height > 1);
  const owns = (el) => !!el && (e.contains(el)
    || [...(e.labels ?? [])].some((l) => l.contains(el)));
  const part = [0.02, 0.1, 0.25, 0.5, 0.75, 0.9, 0.98];
  const onTop = () => boxes().some((b) => part.some((fx) => part.some((fy) =>
    owns(document.elementFromPoint(b.left + b.width * fx, b.top + b.height * fy)))));
  let visible = ringed(), clear = onTop();
  // Even a 0.01 ms transition starts from the old look, and a page may still
  // be settling: what is wrong has to stay wrong for half a second.
  for (const end = performance.now() + 500; (!visible || !clear) && performance.now() < end;) {
    await new Promise(requestAnimationFrame);
    visible = ringed();
    clear = onTop();
  }
  return { label, back, visible, clear };
}"""

_WALK_MISSED = """() => {
  const w = window.__walk;
  w.top.remove();
  return w.want.filter((e) => e.isConnected && !w.seen.has(e) && e.tabIndex >= 0 && !e.disabled)
    .filter((e) => e.type !== 'radio' && e.checkVisibility({ visibilityProperty: true }))
    .map(w.name);
}"""


def keyboard_walk(page: Page, limit: int = 600) -> list[str]:
    """Walk the page by Tab alone, from its top until focus comes round again.

    Reports a stop with no visible focus (2.4.7), a stop hidden behind a bar
    or off screen (2.4.11), focus that goes backwards in the page (2.4.3),
    focus that does not move on (2.1.2) and controls Tab never reached
    (2.1.1). Motion is off during the walk, so a ring is there at once."""
    page.emulate_media(reduced_motion="reduce")
    wanted, positive = page.evaluate(_WALK_SETUP)
    problems = [f"tabindex above 0 on {label}" for label in positive]
    stops = 0
    for _ in range(limit):
        page.keyboard.press("Tab")
        step = page.evaluate(_WALK_STEP)
        if step.get("end"):
            break
        if step.get("stuck"):
            problems.append(f"focus is trapped on {step['label']}")
            break
        if step.get("same"):
            continue
        stops += 1
        if step["back"]:
            problems.append(f"focus goes back to {step['label']}")
        if not step["visible"]:
            problems.append(f"no visible focus on {step['label']}")
        if not step["clear"]:
            problems.append(f"focus is hidden on {step['label']}")
    else:
        problems.append(f"focus never came round in {limit} presses")
    if wanted and not stops:
        problems.append("Tab reached nothing")
    problems += [f"Tab never reached {label}" for label in page.evaluate(_WALK_MISSED)]
    page.emulate_media(reduced_motion="no-preference")
    return problems


# ---- charts -----------------------------------------------------------------

_SILENT_CHARTS = """() => {
  const out = [];
  for (const e of document.querySelectorAll('main svg, main canvas')) {
    const b = e.getBoundingClientRect();
    // The brand and the landing page's moving picture are decoration.
    if (e.closest('app-brand-mark, app-brand-lockup, .flow')) continue;
    // Icons and marks are small; a drawing with data in it is not.
    if (b.width < 60 || b.height < 24 || !e.checkVisibility()) continue;
    const img = e.closest('[role=img]');
    if (img) {
      // A chart says its figures in its name or in the summary inside its figure.
      const figure = img.closest('figure')?.cloneNode(true);
      figure?.querySelectorAll('figcaption, svg').forEach((n) => n.remove());
      const by = (img.getAttribute('aria-labelledby') ?? '').split(/\\s+/).filter(Boolean)
        .map((id) => document.getElementById(id)?.textContent ?? '').join(' ');
      const name = (img.getAttribute('aria-label') || by).trim();
      if (!name) out.push(`unnamed drawing ${img.outerHTML.slice(0, 80)}`);
      else if (!/\\d/.test(name + (figure?.textContent ?? ''))) out.push(`no figures in "${name.slice(0, 80)}"`);
      continue;
    }
    // Decoration is fine beside the figure it draws: the same row or card
    // says the number in text.
    const host = e.closest('tr, li, td, figure, article, section, .card') ?? e.parentElement;
    if (e.closest('[aria-hidden=true]')) {
      if (!/\\d/.test(host?.textContent ?? '')) out.push(`hidden drawing with no figure beside it ${host?.outerHTML.slice(0, 80)}`);
      continue;
    }
    out.push(`drawing with no role ${e.parentElement?.outerHTML.slice(0, 100)}`);
  }
  return [...new Set(out)];
}"""


def silent_charts(page: Page) -> list[str]:
    """Drawings with no text alternative, or with one that has no figures."""
    return [f"chart: {found}" for found in page.evaluate(_SILENT_CHARTS)]


# ---- colour -----------------------------------------------------------------

_COLOUR_ONLY = """() => {
  const probe = document.createElement('span');
  document.body.append(probe);
  const colour = (name) => {
    probe.style.color = `var(${name})`;
    return getComputedStyle(probe).color;
  };
  const tones = [colour('--up'), colour('--down')];
  probe.remove();
  const out = [];
  for (const e of document.querySelectorAll('main *')) {
    const own = [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join('');
    if (!/\\d/.test(own) || !e.checkVisibility() || !tones.includes(getComputedStyle(e).color)) continue;
    // A sign, or a word beside the figure, says what the colour says. A
    // currency or a unit is not a word.
    const term = e.closest('dd')?.previousElementSibling;
    const said = `${term?.tagName === 'DT' ? term.textContent : ''} ${e.getAttribute('aria-label') ?? ''} ${e.textContent}`.trim();
    if (/[+\\-\u2212\u2013]/.test(said) || /\\p{Ll}{2,}/u.test(said) || /^\\D*0([.,]0+)?\\s*%?$/.test(said)) continue;
    out.push(`${e.tagName.toLowerCase()}.${e.className} "${said.slice(0, 60)}"`
      + ` in "${(e.parentElement?.textContent ?? '').trim().replaceAll(/\\s+/g, ' ').slice(0, 60)}"`);
  }
  return [...new Set(out)];
}"""


def colour_only(page: Page) -> list[str]:
    """Figures in the gain or loss colour with neither a sign nor a word."""
    return [f"told by colour alone: {found}" for found in page.evaluate(_COLOUR_ONLY)]
