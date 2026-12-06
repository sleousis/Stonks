/**
 * Focus rules (CHAT-A11Y-4, CHAT-A11Y-6, R1 M) as pure decisions; the view
 * moves focus where these say.
 */

export type FocusTarget = 'composer' | 'retry' | 'order_card' | 'stay';

/** After a stop: from the composer (Escape or its Stop) focus stays; from elsewhere it moves to Retry. */
export function focusAfterStop(from: 'composer' | 'elsewhere' | null): FocusTarget {
  return from === 'elsewhere' ? 'retry' : 'composer';
}

/** After a send focus stays in the composer. */
export function focusAfterSend(): FocusTarget {
  return 'composer';
}

/** Opening a chat focuses the composer. */
export function focusOnOpen(): FocusTarget {
  return 'composer';
}

/**
 * A new suggested order takes focus only when the composer is empty and
 * nothing was typed during the turn; otherwise C-A11Y-4 is announced and focus
 * stays (CHAT-A11Y-6).
 */
export function focusOnSuggestedOrder(
  composerEmpty: boolean,
  typedDuringTurn: boolean,
): FocusTarget {
  return composerEmpty && !typedDuringTurn ? 'order_card' : 'stay';
}

/** Move focus to an element when it exists, without scrolling the page sideways. */
export function focusEl(el: HTMLElement | null | undefined): boolean {
  if (!el) return false;
  el.focus({ preventScroll: false });
  return document.activeElement === el;
}
