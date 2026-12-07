import remend from 'remend';

/**
 * Close what a streaming tail left open: emphasis, inline code, links and
 * code fences (CHAT-STREAM-12). Only ever run on the open last block.
 * Incomplete links show as their text, never as a half URL.
 */
export function heal(tail: string): string {
  try {
    return remend(tail, { linkMode: 'text-only', images: false, htmlTags: true });
  } catch {
    // A healer bug must never blank an answer: show the raw tail.
    return tail;
  }
}
