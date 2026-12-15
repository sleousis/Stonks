import type { Figure, Grounding } from '../../../../api/assistant-events';
import { COPY } from '../copy';
import { dayMonth } from '../message-time';
import { wordsLocale } from '../../../../core/format/format';
import { t } from '../../../../core/i18n/translate';

/** Grounding that has not arrived this long after the text ends marks every figure Unverified (CHAT-GRND, C-GRND-2). */
export const GROUNDING_WAIT_MS = 2000;

const SKIP = new Set(['CODE', 'PRE', 'SCRIPT', 'STYLE', 'BUTTON']);
const MARK_ATTR = 'data-fig';

/** The words a figure mark says to a screen reader and on hover. */
export function figureLabel(f: Figure, timeZone: string): string {
  switch (f.status) {
    case 'verified': {
      const s = f.source;
      if (!s) return t('Checked against Stonks data');
      const at = s.asOf ? dayMonth(s.asOf, timeZone, wordsLocale(), true) : t('now');
      return COPY['C-GRND-3'](s.tool, s.key, at);
    }
    case 'pending':
      return COPY['C-GRND-1'];
    case 'not_from_stonks':
      return COPY['C-GRND-9'];
    case 'data_quality':
      return COPY['C-GRND-15'](f.reason ?? t('see the data page'));
    case 'mixed_modes':
      return COPY['C-GRND-11'];
    case 'mixed_currency':
      return f.reason ?? t('Not added up: different currencies.');
    case 'memory':
      return COPY['C-GRND-14'];
    default:
      return COPY['C-GRND-4-name'];
  }
}

/** Figures plus dates and events from model memory, marked the same way (CHAT-GRND-10). */
export function marksOf(g: Grounding): Figure[] {
  return [
    ...g.figures,
    ...g.memoryClaims.map((m) => ({
      text: m.text,
      occurrence: m.occurrence,
      status: 'memory' as const,
    })),
  ];
}

/** A YYYY-MM-DD day as "12 Dec" (a calendar day: no time zone shift). */
function isoDay(day: string): string {
  const ms = Date.parse(`${day}T12:00:00Z`);
  return Number.isNaN(ms) ? day : dayMonth(ms, 'UTC');
}

/**
 * The lines an answer opens with (CHAT-GRND-5, CHAT-GRND-9): stale prices or
 * an old broker sync, and the past day the answer is about.
 */
export function openingLines(g: Grounding | null, timeZone: string, now: number): string[] {
  if (!g) return [];
  const out: string[] = [];
  if (g.asKnownOn) out.push(COPY['C-GRND-16'](isoDay(g.asKnownOn)));
  if (g.stale?.kind === 'prices')
    out.push(COPY['C-GRND-6'](isoDay(g.stale.day ?? ''), g.stale.sessions ?? 1));
  if (g.stale?.kind === 'broker_sync' && g.stale.at) {
    const mins = Math.max(1, Math.round((now - g.stale.at) / 60000));
    out.push(
      COPY['C-GRND-13'](
        dayMonth(g.stale.at, timeZone, 'en-GB', true),
        mins < 90 ? t('{n} min ago', { n: mins }) : t('{n} h ago', { n: Math.round(mins / 60) }),
      ),
    );
  }
  return out;
}

/** The answer-level state of its figures (shown under the answer). */
export function groundingNote(
  g: Grounding | null,
  textEndedAt: number | null,
  now: number,
): string | null {
  if (g) {
    if (g.state === 'timed_out') return COPY['C-GRND-2'];
    if (g.mostlyUnverified) return COPY['C-GRND-7'];
    return null;
  }
  if (textEndedAt === null) return null;
  return now - textEndedAt >= GROUNDING_WAIT_MS ? COPY['C-GRND-2'] : COPY['C-GRND-1'];
}

/** Remove earlier marks so marking is idempotent across re-renders. */
export function clearMarks(root: HTMLElement): void {
  for (const el of Array.from(root.querySelectorAll(`[${MARK_ATTR}]`))) {
    if (el.tagName === 'BUTTON' || el.getAttribute(MARK_ATTR) === 'note') {
      el.remove();
      continue;
    }
    const parent = el.parentNode;
    if (!parent) continue;
    while (el.firstChild) parent.insertBefore(el.firstChild, el);
    parent.removeChild(el);
    parent.normalize();
  }
}

function textNodes(root: HTMLElement): Text[] {
  const out: Text[] = [];
  const walker = root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      for (let p = n.parentElement; p && p !== root; p = p.parentElement) {
        if (SKIP.has(p.tagName)) return NodeFilter.FILTER_REJECT;
      }
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  for (let n = walker.nextNode(); n; n = walker.nextNode()) out.push(n as Text);
  return out;
}

/**
 * Wraps each figure's n-th occurrence in the rendered answer (CHAT-GRND-1 to
 * CHAT-GRND-4): verified figures get a small source marker button, others a
 * dotted underline with the reason. Built with DOM nodes, never HTML strings.
 * Returns how many figures were marked.
 */
export function markFigures(
  root: HTMLElement,
  figures: readonly Figure[],
  timeZone: string,
  onSource?: (f: Figure, button: HTMLButtonElement) => void,
): number {
  clearMarks(root);
  let marked = 0;
  const doc = root.ownerDocument;
  for (const f of figures) {
    if (!f.text) continue;
    let seen = 0;
    let done = false;
    for (const node of textNodes(root)) {
      let from = 0;
      for (;;) {
        const i = node.data.indexOf(f.text, from);
        if (i < 0) break;
        if (seen === f.occurrence) {
          const range = node.splitText(i);
          range.splitText(f.text.length);
          const span = doc.createElement('span');
          span.setAttribute(MARK_ATTR, f.status);
          span.className = `fig fig-${f.status}`;
          const label = figureLabel(f, timeZone);
          span.title = label;
          range.parentNode!.insertBefore(span, range);
          span.appendChild(range);
          if (f.status !== 'pending') {
            // A button named by its words, with a text glyph as well as colour
            // (CHAT-A11Y-14). A tap shows the words, so touch needs no hover.
            const verified = f.status === 'verified';
            const b = doc.createElement('button');
            b.type = 'button';
            b.className = verified ? 'fig-src' : 'fig-flag';
            b.setAttribute(MARK_ATTR, verified ? 'src' : 'flag');
            b.setAttribute('aria-label', label);
            b.setAttribute('aria-expanded', 'false');
            b.textContent = verified ? '•' : '?';
            if (verified) span.after(b);
            else span.appendChild(b);
            b.addEventListener('click', () =>
              onSource ? onSource(f, b) : toggleNote(span, b, label),
            );
          }
          marked++;
          done = true;
          break;
        }
        seen++;
        from = i + f.text.length;
      }
      if (done) break;
    }
  }
  return marked;
}

/** Show or hide a mark's words as visible text after it (CHAT-A11Y-14). */
function toggleNote(mark: HTMLElement, button: HTMLButtonElement, label: string): void {
  // The flag sits inside the mark, the source marker after it: the note follows both.
  const after = button.parentElement === mark ? mark : button;
  const existing = after.nextElementSibling;
  if (existing?.getAttribute(MARK_ATTR) === 'note') {
    existing.remove();
    button.setAttribute('aria-expanded', 'false');
    return;
  }
  const note = mark.ownerDocument.createElement('span');
  note.className = 'fig-note';
  note.setAttribute(MARK_ATTR, 'note');
  note.textContent = ` (${label})`;
  after.after(note);
  button.setAttribute('aria-expanded', 'true');
}

/** Styles for marks drawn inside rendered markdown (global, the nodes are not in a template). */
export const FIGURE_STYLES = `
  .fig-unverified, .fig-not_from_stonks, .fig-data_quality, .fig-mixed_modes, .fig-mixed_currency, .fig-memory {
    text-decoration: underline dotted var(--warn);
    text-underline-offset: 3px;
  }
  .fig-data_quality, .fig-mixed_modes, .fig-mixed_currency {
    text-decoration-color: var(--down);
  }
  .fig-src {
    display: inline-grid;
    place-items: center;
    min-width: 16px;
    height: 16px;
    margin-left: 1px;
    padding: 0;
    border: 0;
    border-radius: 50%;
    background: transparent;
    color: var(--accent);
    font-size: var(--text-2xs);
    line-height: 1;
    vertical-align: super;
    cursor: pointer;
  }
  .fig-flag {
    /* inline-block: the mark's dotted underline does not run under the glyph. */
    display: inline-block;
    min-width: 0;
    margin-left: 1px;
    padding: 0 2px;
    border: 0;
    background: transparent;
    color: var(--ink);
    font: inherit;
    font-size: var(--text-2xs);
    font-weight: 600;
    vertical-align: super;
    cursor: pointer;
  }
  .fig-note {
    color: var(--muted);
    font-size: var(--text-xs);
  }
  .fig-src:focus-visible,
  .fig-flag:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  @media (pointer: coarse) {
    .fig-src,
    .fig-flag {
      min-width: 24px;
      height: 24px;
    }
  }
`;
