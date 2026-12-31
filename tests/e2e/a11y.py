"""Accessibility measurements the browser gates share (WCAG 2.2 AA).

Each function reads one open page and returns the problems it found as plain
sentences, so a gate can collect every page before it fails.

- :data:`AXE_OPTIONS`: the rule tags every axe run uses.
- :func:`small_targets`: controls below the size a finger or a mouse needs.
- :func:`sideways_scroll`: the page is wider than the screen.
- :func:`keyboard_walk`: the whole page by Tab alone.
- :func:`silent_charts`: drawings a screen reader gets nothing from.
- :func:`colour_only`: gains and losses told by colour alone.
- :func:`clipped_text`: text a box cuts off at 320 px or 200 % zoom.
- :func:`mark_actions`, :func:`lost_actions`: controls a smaller size takes away.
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

#: How many px in a row press the control on the line through (x, y), up to
#: ``min`` each way. The whole span counts, not two points at the ends: the
#: browser rounds the edges of a layer to whole pixels, so a point 1 px inside
#: them hit a 22 px link at some scroll positions and missed it at others, and
#: a link stretched over its row is not centred on its text.
PRESS_SPAN = """
  const pressSpan = (x, y, dx, dy, min, hit) => {
    const reach = (way) => {
      let n = 0;
      while (n < min && hit(document.elementFromPoint(x + way * dx * n, y + way * dy * n))) n += 0.25;
      return Math.max(0, n - 0.25);
    };
    return reach(-1) + reach(1);
  };"""

_SMALL_TARGETS = """([selector, min]) => {/* PRESS_SPAN */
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
    // pill): ask the page how far a finger still hits it.
    e.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    box = union([e, ...(choice ? [...(e.labels ?? [])] : [])]
      .map((p) => p.getBoundingClientRect()).filter((b) => b.width > 1 && b.height > 1));
    const cx = box.left + box.width / 2, cy = box.top + box.height / 2;
    const span = (dx, dy) => pressSpan(cx, cy, dx, dy, min, (el) => hits(e, el));
    const wide = box.width >= min - 0.5 || span(1, 0) >= min - 0.5;
    const tall = box.height >= min - 0.5 || span(0, 1) >= min - 0.5;
    if (wide && tall) continue;
    const name = (e.getAttribute('aria-label') || e.textContent || e.id || '').trim();
    const where = e.closest('[class]:not(a, button, input)')?.className ?? '';
    out.push(`${e.tagName.toLowerCase()}.${String(e.className).trim().replaceAll(/\\s+/g, '.')}`
      + ` "${name.replaceAll(/\\s+/g, ' ').slice(0, 40)}" ${Math.round(box.width)}x${Math.round(box.height)}`
      + ` in ${e.parentElement?.closest('[class], app-root > *')?.tagName.toLowerCase()}.${String(where).slice(0, 40)}`);
  }
  window.scrollTo(0, 0);
  return [...new Set(out)];
}""".replace("/* PRESS_SPAN */", PRESS_SPAN)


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


# ---- reflow: nothing cut off, nothing lost ------------------------------------

#: Text a box cuts off at its edge. A box that scrolls keeps its content
#: reachable, and an ellipsis with the full words in a ``title`` or an
#: ``aria-label`` keeps them too. Visually hidden text (a 1 px box with a clip)
#: is for screen readers and is skipped (WCAG 1.4.4, 1.4.10).
_CLIPPED = """() => {
  const out = [];
  const tiny = (b) => b.width <= 2 || b.height <= 2;
  const skip = 'svg, svg *, canvas, img, video, input, select, textarea, option, script, style, [aria-hidden=true], [aria-hidden=true] *';
  for (const e of document.body.querySelectorAll('*')) {
    if (e.matches(skip) || !e.checkVisibility({ visibilityProperty: true })) continue;
    const s = getComputedStyle(e);
    const cutX = ['hidden', 'clip'].includes(s.overflowX) && e.scrollWidth > e.clientWidth + 1;
    const cutY = ['hidden', 'clip'].includes(s.overflowY) && e.scrollHeight > e.clientHeight + 1;
    if (!cutX && !cutY) continue;
    const box = e.getBoundingClientRect();
    if (tiny(box) || e.closest('.visually-hidden')) continue;
    const text = (e.innerText ?? '').trim();
    if (!text) continue;
    // Shown elsewhere in full: a tooltip or the accessible name.
    const full = e.closest('[title], [aria-label]');
    if (cutX && !cutY && s.textOverflow === 'ellipsis' && full) continue;
    // The cut part holds no text: a box clipped only by its own padding or
    // a decoration. Every line of text this box clips (not a scrolling box
    // inside it) must sit inside the box.
    const clipper = (n) => {
      for (let p = n.parentElement; p; p = p.parentElement)
        if (getComputedStyle(p).overflowX !== 'visible' || getComputedStyle(p).overflowY !== 'visible') return p;
      return null;
    };
    const walk = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    let lost = false;
    for (let t = walk.nextNode(); t && !lost; t = walk.nextNode()) {
      if (!t.data.trim() || clipper(t) !== e || !t.parentElement.checkVisibility()) continue;
      const range = document.createRange();
      range.selectNodeContents(t);
      lost = [...range.getClientRects()].some((r) => r.width > 1 && r.height > 1
        && (r.right > box.right + 1 || r.bottom > box.bottom + 1 || r.left < box.left - 1));
    }
    if (!lost && !(cutX && s.textOverflow === 'ellipsis')) continue;
    out.push(`${e.tagName.toLowerCase()}.${String(e.className).trim().replaceAll(/\\s+/g, '.')}`
      + ` "${text.replaceAll(/\\s+/g, ' ').slice(0, 50)}"`);
  }
  return [...new Set(out)].slice(0, 12);
}"""


def clipped_text(page: Page) -> list[str]:
    """Text a box cuts off with no way to read the rest."""
    return [f"cut off: {found}" for found in page.evaluate(_CLIPPED)]


#: Marks every control a person can see now, by its name, so a later
#: :func:`lost_actions` at a smaller size finds the same elements.
_MARK_ACTIONS = """(selector) => {
  let n = 0;
  for (const e of document.querySelectorAll(selector)) {
    if (!e.checkVisibility({ visibilityProperty: true }) || e.closest('[inert], [aria-hidden=true]')) continue;
    e.setAttribute('data-reflow-seen', String(n++));
  }
  return n;
}"""

#: Every name a control goes by: its aria-label, its labels and its text as
#: shown (``innerText`` keeps the break between a name and its blurb).
_NAMES = """(e) => [e.getAttribute('aria-label'), ...[...(e.labels ?? [])].map((l) => l.innerText), e.innerText]
    .map((n) => (n ?? '').replaceAll(/\\s+/g, ' ').trim()).filter(Boolean)"""

#: The names of every control shown now.
_VISIBLE_NAMES = f"""(selector) => {{
  const names = {_NAMES};
  return [...document.querySelectorAll(selector)]
    .filter((e) => e.checkVisibility({{ visibilityProperty: true }})).flatMap(names);
}}"""

#: Controls seen at full size that are not visible now and not in a closed
#: ``details``, dialog or popover. A control the page drew again at the new
#: size counts when one with the same name shows. A menu button is not an
#: action itself: what it opens is checked by name. Three moves are allowed: a
#: contents link whose section still shows, a table column the data table
#: moves into its row detail on tablets (its values stay one press away), and
#: a column its phone cards leave out (``mobile: 'hide'``, a supporting figure
#: the row's own page shows). A table with nothing to put in a row detail
#: marks those columns ``hide-phone`` only.
_LOST_ACTIONS = f"""(selector) => {{
  const names = {_NAMES};
  const shown = (e) => e.checkVisibility({{ visibilityProperty: true }});
  const visible = new Set([...document.querySelectorAll(selector)].filter(shown).flatMap(names));
  const folded = (e) => !!e.closest('details:not([open]), dialog:not([open]), [popover]:not(:popover-open)');
  const out = [];
  for (const e of document.querySelectorAll('[data-reflow-seen]')) {{
    if (shown(e) || folded(e) || e.hasAttribute('aria-expanded')) continue;
    // A link to a part of this page that still shows: a contents list.
    const target = e.hash && e.pathname === location.pathname && document.getElementById(e.hash.slice(1));
    if (target && shown(target)) continue;
    // A table's supporting column: in its row detail on tablets, off its phone cards.
    if (e.closest('th.hide-tablet, th.hide-phone')) continue;
    if (names(e).some((n) => visible.has(n))) continue;
    out.push({{ tag: e.tagName.toLowerCase(), names: names(e) }});
  }}
  for (const e of document.querySelectorAll('[data-reflow-seen]')) e.removeAttribute('data-reflow-seen');
  return out;
}}"""

#: Menu and disclosure buttons shown now, closed.
_OPENERS = "button[aria-expanded=false]:visible, details:not([open]) > summary:visible"
_FRAMES = "() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))"


def mark_actions(page: Page) -> int:
    """Marks the controls shown at this size; returns how many."""
    return page.evaluate(_MARK_ACTIONS, _CONTROLS)


def lost_actions(page: Page) -> list[str]:
    """Controls marked by :func:`mark_actions` that a person cannot reach now.

    A control is reached when it shows, when one with the same name shows, or
    when a menu or disclosure button shown now opens onto one with its name
    (one press away). Each is opened, read and closed again.
    """
    lost = page.evaluate(_LOST_ACTIONS, _CONTROLS)
    if not lost:
        return []
    reachable: set[str] = set(page.evaluate(_VISIBLE_NAMES, _CONTROLS))
    for opener in page.locator(_OPENERS).element_handles():
        if not opener.is_visible():
            continue
        opener.click()
        page.evaluate(_FRAMES)
        reachable.update(page.evaluate(_VISIBLE_NAMES, _CONTROLS))
        page.keyboard.press("Escape")
        page.evaluate(_FRAMES)
        if opener.evaluate(_STILL_OPEN):
            opener.click()
            page.evaluate(_FRAMES)
    return [
        f'action lost: {item["tag"]} "{(item["names"] or [""])[0][:40]}"'
        for item in lost
        if not any(_reached(name, reachable) for name in item["names"])
    ]


_STILL_OPEN = """(e) => e.isConnected && (e.getAttribute('aria-expanded') === 'true'
  || (e.tagName === 'SUMMARY' && e.parentElement.open))"""


def _reached(name: str, reachable: set[str]) -> bool:
    """The same name, or one that goes on after it ("Today" in "Today G T")."""
    return name in reachable or any(r.startswith((f"{name} ", f"{name},")) for r in reachable)
