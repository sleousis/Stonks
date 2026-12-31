import type { Figure, Grounding } from '../../../../api/assistant-events';
import { COPY } from '../copy';
import { dayMonth } from '../message-time';
import { msg, t } from '../../../../core/i18n/translate';
import { mismatchWords, sourceWords } from './figure-source';

/** Grounding that has not arrived this long after the text ends marks every figure Unverified (CHAT-GRND, C-GRND-2). */
export const GROUNDING_WAIT_MS = 2000;

const SKIP = new Set(['CODE', 'PRE', 'SCRIPT', 'STYLE', 'BUTTON']);
const MARK_ATTR = 'data-fig';

/** The words a figure mark says to a screen reader and on hover. */
export function figureLabel(f: Figure, timeZone: string): string {
  switch (f.status) {
    case 'verified':
      return f.source ? sourceWords(f.source, timeZone) : t('Checked against Stonks data');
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
    default: {
      const held = mismatchWords(f);
      return held ? `${COPY['C-GRND-4-name']}. ${held}` : COPY['C-GRND-4-name'];
    }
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

/** "Broker data as of 15 Dec, 14:00, last sync 2 h ago." (CHAT-GRND-20). */
function syncText(at: number, failed: boolean, timeZone: string, now: number): string {
  const mins = Math.max(1, Math.round((now - at) / 60000));
  const age =
    mins < 90 ? t('{n} min ago', { n: mins }) : t('{n} h ago', { n: Math.round(mins / 60) });
  const time = dayMonth(at, timeZone, 'en-GB', true);
  return failed ? COPY['C-GRND-21'](time, age) : COPY['C-GRND-13'](time, age);
}

/** The server's reasons in the console language (CHAT-TOOL-17). */
const REASONS: Readonly<Record<string, string>> = {
  'timed out': msg('timed out'),
  timed_out: msg('timed out'), // answers stored before the words
  failed: msg('failed'),
  declined: msg('declined'),
  "uses today's data": msg("uses today's data"),
};

/**
 * One line naming what could not be checked and why: a tool that failed,
 * timed out or was declined, or a read that used today's data for a past
 * day (CHAT-TOOL-17, CHAT-GRND-9). Null when everything was checked.
 */
export function notCheckedLine(g: Grounding | null): string | null {
  const items = g?.notChecked ?? [];
  if (!items.length) return null;
  const reason = (r: string) => t(REASONS[r] ?? r);
  if (items.length === 1) return COPY['C-GRND-5'](items[0].what, reason(items[0].reason));
  return COPY['C-GRND-5-many'](
    items.map((n) => COPY['C-GRND-5-item'](n.what, reason(n.reason))).join(', '),
  );
}

/**
 * The lines an answer opens with: what could not be checked (CHAT-TOOL-17),
 * mostly unchecked numbers (CHAT-GRND-16),
 * the past day the answer is about (CHAT-GRND-9), stale prices or an old or
 * failed broker sync (CHAT-GRND-5, CHAT-GRND-20), and a test that starts
 * before the model's training cutoff (CHAT-GRND-19).
 */
export function openingLines(g: Grounding | null, timeZone: string, now: number): string[] {
  if (!g) return [];
  const out: string[] = [];
  const missing = notCheckedLine(g);
  if (missing) out.push(missing);
  if (g.state === 'checked' && g.mostlyUnverified) out.push(COPY['C-GRND-7']);
  if (g.asKnownOn) out.push(COPY['C-GRND-16'](isoDay(g.asKnownOn)));
  if (g.stale?.kind === 'prices')
    out.push(COPY['C-GRND-6'](isoDay(g.stale.day ?? ''), g.stale.sessions ?? 1));
  if (g.stale?.kind === 'broker_sync' && g.stale.at)
    out.push(syncText(g.stale.at, !!g.brokerSync?.failed, timeZone, now));
  const before = (g.cutoff ?? []).find((c) => !c.after);
  if (before) out.push(COPY['C-GRND-19'](isoDay(before.cutoff)));
  return out;
}

/**
 * Plain facts under the answer: a fresh broker sync's time (CHAT-GRND-20)
 * and a test that lies after the model's training cutoff (CHAT-GRND-19).
 */
export function quietLines(g: Grounding | null, timeZone: string, now: number): string[] {
  if (!g) return [];
  const out: string[] = [];
  const sync = g.brokerSync;
  if (sync && !sync.stale && g.stale?.kind !== 'broker_sync')
    out.push(syncText(sync.at, sync.failed, timeZone, now));
  const notes = g.cutoff ?? [];
  if (notes.length && notes.every((c) => c.after))
    out.push(COPY['C-GRND-12'](isoDay(notes[0].cutoff)));
  return out;
}

/** The answer-level state of its figures (shown under the answer). */
export function groundingNote(
  g: Grounding | null,
  textEndedAt: number | null,
  now: number,
): string | null {
  if (g) {
    // Mostly unchecked numbers open the answer instead (CHAT-GRND-16).
    if (g.state === 'timed_out') return COPY['C-GRND-2'];
    return null;
  }
  if (textEndedAt === null) return null;
  return now - textEndedAt >= GROUNDING_WAIT_MS ? COPY['C-GRND-2'] : COPY['C-GRND-1'];
}

/** Remove earlier marks so marking is idempotent across re-renders. */
export function clearMarks(root: HTMLElement): void {
  for (const el of Array.from(root.querySelectorAll(`[${MARK_ATTR}]`))) {
    // Buttons and the screen-reader note are added nodes: they go entirely.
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
 * dotted underline with the reason. A tap on either says it in words. Built
 * with DOM nodes, never HTML strings. Returns how many figures were marked.
 */
export interface FigureActions {
  /** "Compute it" on a figure not from Stonks data (CHAT-GRND-15). */
  onCompute?: (f: Figure) => void;
  /** "See why" on a data-quality mark (CHAT-GRND-17). */
  onLink?: (link: string) => void;
}

function actionButton(doc: Document, text: string, run: () => void): HTMLButtonElement {
  const b = doc.createElement('button');
  b.type = 'button';
  b.className = 'fig-act';
  b.setAttribute(MARK_ATTR, 'act');
  b.textContent = text;
  b.addEventListener('click', run);
  return b;
}

export function markFigures(
  root: HTMLElement,
  figures: readonly Figure[],
  timeZone: string,
  onSource?: (f: Figure, button: HTMLButtonElement) => void,
  actions: FigureActions = {},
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
          // i18n-ok: class names.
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
            b.textContent = verified ? '•' : '?';
            if (verified) span.after(b);
            else span.appendChild(b);
            // Every mark is a disclosure: a tap shows its words beside the
            // figure, and "Show data" there opens the tool card behind it.
            b.setAttribute('aria-expanded', 'false');
            const open = onSource && f.source?.toolCallId ? () => onSource(f, b) : undefined;
            b.addEventListener('click', () => toggleNote(span, b, label, open));
            if (!verified) {
              const { onCompute, onLink } = actions;
              const link = f.link;
              if (f.status === 'not_from_stonks' && f.computable && onCompute)
                span.after(actionButton(doc, COPY['C-GRND-17'], () => onCompute(f)));
              else if (f.status === 'data_quality' && link && onLink)
                span.after(actionButton(doc, COPY['C-GRND-20'], () => onLink(link)));
            }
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

/** Show or hide a mark's words as visible text after it (CHAT-A11Y-14), with the way to its data. */
function toggleNote(
  mark: HTMLElement,
  button: HTMLButtonElement,
  label: string,
  open?: () => void,
): void {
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
  if (open) note.append(actionButton(mark.ownerDocument, COPY['C-GRND-26'], open));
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
    /* A wavy line as well as red: forced colours keep the difference (CHAT-A11Y-17). */
    text-decoration-style: wavy;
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
  .fig-act {
    display: inline;
    margin: 0 0 0 var(--space-1);
    padding: 0 var(--space-1);
    border: var(--border-rule) solid var(--rule);
    border-radius: var(--radius-sm);
    background: transparent;
    color: var(--accent);
    font: inherit;
    font-size: var(--text-xs);
    line-height: 1.4;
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
  /* In a table cell the note stands under its figure and wraps: one long
     line would push the figure out of view. */
  td .fig-note {
    display: block;
    max-width: 26ch;
    font-family: var(--font-sans);
    white-space: normal;
  }
  td.num .fig-note {
    margin-left: auto;
  }
  @media (max-width: 479.98px) {
    /* A stacked row is a label and a value (md-table): the marker stays
       beside its figure, the note takes the line below both. */
    tr td:has(.fig-src, .fig-flag) {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
    }
    tr td:has(.fig-src, .fig-flag)::before {
      flex: 0 0 max(6rem, 40%);
    }
    tr td .fig-note {
      flex: 0 0 100%;
      max-width: none;
      margin: 0;
    }
  }
  .fig-act:focus-visible,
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
    .fig-act {
      display: inline-block;
      min-height: 44px;
      padding: 0 var(--space-2);
    }
  }
`;
