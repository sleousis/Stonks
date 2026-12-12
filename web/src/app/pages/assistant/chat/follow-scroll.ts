import { signal } from '@angular/core';

/** Within this many px of the bottom the transcript follows new text (CHAT-STREAM-2). */
export const FOLLOW_THRESHOLD_PX = 60;

export interface ScrollBox {
  scrollTop: number;
  scrollHeight: number;
  clientHeight: number;
}

export function nearBottom(box: ScrollBox, threshold = FOLLOW_THRESHOLD_PX): boolean {
  return box.scrollHeight - box.scrollTop - box.clientHeight <= threshold;
}

/**
 * Follows the end of the transcript only while the reader is within 60 px of
 * the bottom (CHAT-STREAM-2). Scrolled up during a turn, the "Jump to latest"
 * pill shows; tapping it scrolls to the end and follows again (CHAT-STREAM-3).
 *
 * Only the reader moving up stops the follow. Text, a tool row or a widget
 * can grow the transcript between our own jump to the end and its scroll
 * event, and a redrawn answer can shorten it for a moment so the browser
 * moves scrollTop up on its own. Neither is the reader leaving the end: a
 * move up counts only within INTENT_MS of a wheel, touch, key or pointer
 * press on the transcript (noteUserIntent).
 */
/** How long after a wheel, touch, key or pointer press a move up counts as the reader's. */
export const INTENT_MS = 1000;

export class FollowScroll {
  readonly following = signal(true);
  /** Show the pill: the reader is above the end and something new is below. */
  readonly showJump = signal(false);
  /** scrollTop at the last scroll event: a smaller one is the reader moving up. */
  private lastTop = Number.POSITIVE_INFINITY;
  private intentAt = Number.NEGATIVE_INFINITY;

  constructor(
    private readonly box: () => (ScrollBox & { scrollTo?: (o: ScrollToOptions) => void }) | null,
    private readonly now: () => number = () => Date.now(),
  ) {}

  /** The reader touched the transcript (wheel, touch, key, pointer): a move up now is theirs. */
  noteUserIntent(): void {
    this.intentAt = this.now();
  }

  /** Call on every scroll event of the transcript. */
  onScroll(running: boolean): void {
    const b = this.box();
    if (!b) return;
    const near = nearBottom(b);
    const first = this.lastTop === Number.POSITIVE_INFINITY;
    const movedUp = b.scrollTop < this.lastTop;
    this.lastTop = b.scrollTop;
    if (near) this.following.set(true);
    else if (first) this.following.set(false);
    else if (movedUp) {
      if (this.now() - this.intentAt <= INTENT_MS) this.following.set(false);
      else if (this.following()) this.toEnd(false);
    }
    this.showJump.set(!this.following() && running);
  }

  /** Call after content grew (once per frame batch). Follows when the reader is at the end. */
  afterGrow(running: boolean): void {
    const b = this.box();
    if (!b) return;
    // The reader may have moved up after their press, with the browser's
    // scroll event for that move still to come (it fires once per frame).
    // Jumping to the end now would undo their move and the scroll event
    // would then find them at the end, so the pill would never show.
    if (this.following() && this.readerMovedUp(b)) this.following.set(false);
    if (this.following()) {
      this.toEnd(false);
      this.showJump.set(false);
    } else {
      this.showJump.set(running || this.showJump());
    }
  }

  /** Above the end, above the last scroll event's position, and within INTENT_MS of a press. */
  private readerMovedUp(b: ScrollBox): boolean {
    return (
      this.lastTop !== Number.POSITIVE_INFINITY &&
      b.scrollTop < this.lastTop &&
      !nearBottom(b) &&
      this.now() - this.intentAt <= INTENT_MS
    );
  }

  jump(): void {
    this.following.set(true);
    this.showJump.set(false);
    this.toEnd(true);
  }

  toEnd(smooth: boolean): void {
    const b = this.box();
    if (!b) return;
    const top = b.scrollHeight;
    const reduced =
      typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (b.scrollTo) b.scrollTo({ top, behavior: smooth && !reduced ? 'smooth' : 'auto' });
    else b.scrollTop = top;
  }
}
