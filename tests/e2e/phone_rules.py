"""The phone rules, measured on the page that is open (REQ-QUAL-LIFT-6).

Every page on a phone and on a touch screen of any size: no sideways page
scroll, every control at least 44 x 44 px, text in a field at least 16 px (or
iOS zooms the page), no text under 12 px, and nothing a person can press that
only shows on hover.
Each check returns the problems it found, so a sweep can look at every page
before it fails. ``test_phone_rules.py`` proves each one on a planted fault.
"""

from __future__ import annotations

from collections.abc import Iterable

from playwright.sync_api import Page

from tests.e2e.a11y import PRESS_SPAN

#: The narrowest and the widest phone the console is made for.
PHONES = (360, 430)
#: Every width the rules hold at, with touch: two tablets, a laptop with a
#: touch screen, a page at 400 % zoom, and the phones last, so a check leaves
#: the page as a phone shows it.
WIDTHS = (1280, 1024, 768, 320, *PHONES)
HEIGHT = 800
TARGET_PX = 44
FIELD_PX = 16
TEXT_PX = 12

_CONTROLS = (
    "a[href], button, input:not([type=hidden]), select, textarea, summary,"
    " [role=button], [role=link], [role=checkbox], [role=switch], [role=radio], [role=tab],"
    " [role=menuitem], [role=option]"
)

# An open dialog makes the page behind it inert, so only the dialog counts.
_SMALL = """([selector, min]) => {/* PRESS_SPAN */
  const root = [...document.querySelectorAll('dialog:modal')].at(-1) ?? document;
  const shown = (e) => e.checkVisibility({ visibilityProperty: true, opacityProperty: true })
    && !e.closest('[inert], [aria-hidden=true]');
  // WCAG 2.5.8: a link inside a sentence takes the height of its line.
  const inSentence = (e) => e.tagName === 'A' && getComputedStyle(e).display === 'inline'
    && (e.parentElement?.textContent ?? '').trim().length > e.textContent.trim().length + 1;
  const labels = (e) => e.matches('input[type=checkbox], input[type=radio], input[type=file]')
    ? [...(e.labels ?? [])] : [];
  const area = (e) => {
    const boxes = [e, ...labels(e)].map((p) => p.getBoundingClientRect())
      .filter((b) => b.width > 1 && b.height > 1);
    if (!boxes.length) return null;
    const left = Math.min(...boxes.map((b) => b.left)), top = Math.min(...boxes.map((b) => b.top));
    return { left, top, width: Math.max(...boxes.map((b) => b.right)) - left,
      height: Math.max(...boxes.map((b) => b.bottom)) - top };
  };
  const big = (b) => b.width >= min - 0.5 && b.height >= min - 0.5;
  const out = new Set();
  const at = [window.scrollX, window.scrollY];
  for (const e of root.querySelectorAll(selector)) {
    if (!shown(e) || inSentence(e)) continue;
    let b = area(e);
    if (!b || big(b)) continue;
    // A pseudo-element can make the press area larger than the box: ask the
    // page how far a finger still presses it.
    e.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    b = area(e);
    const x = b.left + b.width / 2, y = b.top + b.height / 2;
    const presses = (el) => !!el && [e, ...labels(e)].some((p) => p.contains(el));
    const span = (dx, dy) => pressSpan(x, y, dx, dy, min, presses);
    const wide = b.width >= min - 0.5 || span(1, 0) >= min - 0.5;
    const tall = b.height >= min - 0.5 || span(0, 1) >= min - 0.5;
    if (wide && tall) continue;
    const name = (e.getAttribute('aria-label') || e.textContent || e.id).trim().replace(/\\s+/g, ' ');
    const host = e.closest('[class]') === e ? e.parentElement?.closest('[class]') : e.closest('[class]');
    out.add(`${e.tagName.toLowerCase()}.${e.className} "${name.slice(0, 40)}"`
      + ` ${Math.round(b.width)}x${Math.round(b.height)} in .${host?.className ?? ''}`);
  }
  window.scrollTo(...at);
  return [...out];
}""".replace("/* PRESS_SPAN */", PRESS_SPAN)

# A rule with :hover that shows something says what it shows: take :hover out
# of its selector and look for a control hidden at rest. A rule that also
# names :focus or :focus-within does not help a finger, so it counts too.
_HOVER_ONLY = """(selector) => {
  const shows = (s) => (s.opacity && Number(s.opacity) > 0)
    || s.visibility === 'visible' || (s.display && s.display !== 'none');
  const found = new Set();
  const walk = (rules) => {
    for (const rule of rules) {
      if (rule.media && !matchMedia(rule.media.mediaText).matches) continue;
      if (rule.selectorText?.includes(':hover') && shows(rule.style)) {
        for (const one of rule.selectorText.split(/,(?![^(]*\\))/)) {
          if (!one.includes(':hover')) continue;
          let hits = [];
          try { hits = document.querySelectorAll(one.replaceAll(':hover', '') || '*'); } catch { continue; }
          for (const e of hits) {
            const control = e.matches(selector) ? e : e.querySelector(selector);
            if (!control || e.closest('[inert], [aria-hidden=true], dialog:not([open])')) continue;
            if (!e.checkVisibility({ visibilityProperty: true, opacityProperty: true }))
              found.add(`${one.trim()} shows "${(control.getAttribute('aria-label') || control.textContent).trim().slice(0, 40)}"`);
          }
        }
      }
      if (rule.cssRules?.length) walk(rule.cssRules);
    }
  };
  for (const sheet of document.styleSheets) walk(sheet.cssRules);
  return [...found];
}"""

# What opens a keyboard. A select counts too: iOS zooms into it.
_SMALL_FIELDS = """(min) => {
  const root = [...document.querySelectorAll('dialog:modal')].at(-1) ?? document;
  const quiet = 'input:is([type=hidden], [type=checkbox], [type=radio], [type=range], [type=color],'
    + ' [type=file], [type=button], [type=submit])';
  const out = new Set();
  for (const e of root.querySelectorAll('input, select, textarea')) {
    if (e.matches(quiet) || !e.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    // The sign-up trap for bots: nobody sees it or can reach it.
    if (e.closest('[inert]') || (e.tabIndex < 0 && e.closest('[aria-hidden=true]'))) continue;
    const size = parseFloat(getComputedStyle(e).fontSize);
    if (size >= min) continue;
    const name = e.labels?.[0]?.textContent || e.getAttribute('aria-label') || e.id;
    out.add(`${e.tagName.toLowerCase()} "${name.trim().replace(/\\s+/g, ' ').slice(0, 40)}" ${size} px`);
  }
  return [...out];
}"""

# Every word on the page, also one a screen reader skips: people still see it.
_SMALL_TEXT = """(min) => {
  const root = [...document.querySelectorAll('dialog:modal')].at(-1) ?? document.body;
  const words = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const out = new Map();
  while (words.nextNode()) {
    const text = words.currentNode.textContent.trim(), e = words.currentNode.parentElement;
    if (!text || !e || e.closest('script, style, noscript, .visually-hidden, .skip-link')) continue;
    const size = parseFloat(getComputedStyle(e).fontSize);
    if (size >= min - 0.01) continue;
    if (!e.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    const what = `${e.tagName.toLowerCase()}.${e.getAttribute('class') ?? ''}`;
    if (!out.has(what)) out.set(what, `${what} "${text.slice(0, 30)}" ${+size.toFixed(2)} px`);
  }
  return [...out.values()];
}"""

_TWO_FRAMES = "() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))"


def small_targets(page: Page) -> list[str]:
    """Controls whose press area is under 44 px in either direction."""
    return [f"under 44 px: {t}" for t in page.evaluate(_SMALL, [_CONTROLS, TARGET_PX])]


def small_fields(page: Page) -> list[str]:
    """Fields whose text is under 16 px: iOS zooms the page when one gets the focus."""
    return [f"field text under 16 px: {f}" for f in page.evaluate(_SMALL_FIELDS, FIELD_PX)]


def small_text(page: Page) -> list[str]:
    """Text under 12 px (REQ-UX-DS-5)."""
    return [f"text under 12 px: {t}" for t in page.evaluate(_SMALL_TEXT, TEXT_PX)]


def sideways_scroll(page: Page) -> list[str]:
    """The page itself is wider than the screen. Wide content may scroll in its own box."""
    wide, screen, sheet, room = page.evaluate(
        """() => { const e = document.documentElement;
        const d = [...document.querySelectorAll('dialog:modal')].at(-1);
        return [e.scrollWidth, e.clientWidth, d?.scrollWidth ?? 0, d?.clientWidth ?? 0]; }"""
    )
    found = [f"scrolls sideways: {wide} px on a {screen} px screen"] if wide > screen else []
    # A dialog scrolls on its own, so the page never shows that it is too wide.
    if sheet > room:
        found.append(f"dialog scrolls sideways: {sheet} px in {room} px")
    return found


def hover_only(page: Page) -> list[str]:
    """Controls a style shows on hover and hides from a finger."""
    return [f"only on hover: {h}" for h in page.evaluate(_HOVER_ONLY, _CONTROLS)]


def phone_problems(page: Page, widths: Iterable[int] = WIDTHS) -> list[str]:
    """Every phone rule on the open page, at each width."""
    found = []
    for width in widths:
        page.set_viewport_size({"width": width, "height": HEIGHT})
        page.evaluate(_TWO_FRAMES)
        problems = [
            *sideways_scroll(page),
            *small_targets(page),
            *small_fields(page),
            *small_text(page),
            *hover_only(page),
        ]
        found += [f"{width} px: {p}" for p in problems]
    return found
