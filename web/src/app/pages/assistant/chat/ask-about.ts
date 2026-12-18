/**
 * "Ask about this" (CHAT-CONV-18): text selected inside one answer can be
 * put into the composer as a quoted block, so the next question says what it
 * is about. Nothing is sent.
 */

/** The longest quote kept, in characters. */
export const QUOTE_MAX = 600;

/** The selection as a Markdown quote: "> " per line, blank lines dropped. */
export function quoteBlock(text: string, max = QUOTE_MAX): string {
  let body = text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
    .join('\n');
  if (body.length > max) body = `${body.slice(0, max).trimEnd()}…`;
  return body
    .split('\n')
    .map((l) => `> ${l}`)
    .join('\n');
}

/** The composer text with the quote on top and room to write under it. */
export function withQuote(quote: string, typed: string): string {
  return `${quote}\n\n${typed}`;
}

/**
 * The text selected inside one answer of `root`, or null: an empty
 * selection, your own message, or a selection across two messages.
 */
export function answerSelection(sel: Selection | null, root: HTMLElement): string | null {
  if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
  const text = sel.toString().trim();
  if (!text) return null;
  const answerOf = (n: Node | null): Element | null => {
    const el = n instanceof Element ? n : (n?.parentElement ?? null);
    const a = el?.closest('article[data-role="assistant"]') ?? null;
    return a && root.contains(a) ? a : null;
  };
  const from = answerOf(sel.anchorNode);
  return from && from === answerOf(sel.focusNode) ? text : null;
}
