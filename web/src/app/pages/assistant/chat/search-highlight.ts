/**
 * The match of a message search inside the opened message (CHAT-LIST-6).
 *
 * The search matches each word as a prefix, so the opened message marks the
 * first place the whole query appears, or else the first word. Where the
 * browser has the CSS Custom Highlight API the match is painted without
 * touching the page's nodes. Elsewhere one <mark> wraps the match inside a
 * single text node, which is enough for a highlight that stays until the
 * chat is opened again.
 */

export const HIGHLIGHT_NAME = 'stonks-search-hit';

/** A case-blind pattern for `text`. The `i` flag compares one character at a
 * time, so match offsets are offsets in the original text, even where lower
 * case would change its length (as with 'İ'). */
function pattern(text: string): RegExp {
  return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'iu');
}

/** The text nodes under `root` in reading order, skipping hidden headings. */
function textNodes(root: HTMLElement): Text[] {
  const doc = root.ownerDocument;
  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) =>
      (n.parentElement?.closest('.visually-hidden') ?? null)
        ? NodeFilter.FILTER_REJECT
        : NodeFilter.FILTER_ACCEPT,
  });
  const out: Text[] = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) out.push(n as Text);
  return out;
}

/** A range over the first match of `query` in `root`, or null. */
export function findMatch(root: HTMLElement, query: string): Range | null {
  const words = query.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return null;
  const nodes = textNodes(root);
  for (const needle of [words.join(' '), words[0]]) {
    const want = pattern(needle);
    for (const node of nodes) {
      const hit = want.exec(node.data);
      if (hit) {
        const range = root.ownerDocument.createRange();
        range.setStart(node, hit.index);
        range.setEnd(node, hit.index + hit[0].length);
        return range;
      }
    }
  }
  return null;
}

interface HighlightRegistry {
  set(name: string, value: unknown): void;
  delete(name: string): void;
}

/**
 * Mark the first match of `query` in `root`. True when something was marked.
 * The message itself also gets `data-search-hit`, so it stands out even when
 * the match sits in text that is collapsed.
 */
export function highlightMatch(root: HTMLElement, query: string): boolean {
  const range = findMatch(root, query);
  if (!range) return false;
  root.setAttribute('data-search-hit', '');
  const win = root.ownerDocument.defaultView as unknown as {
    Highlight?: new (r: Range) => unknown;
    CSS?: { highlights?: HighlightRegistry };
  } | null;
  const registry = win?.CSS?.highlights;
  if (registry && win?.Highlight) {
    registry.set(HIGHLIGHT_NAME, new win.Highlight(range));
    return true;
  }
  const mark = root.ownerDocument.createElement('mark');
  mark.className = 'search-hit';
  range.surroundContents(mark);
  return true;
}
