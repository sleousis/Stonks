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
 */
export class FollowScroll {
  readonly following = signal(true);
  /** Show the pill: the reader is above the end and something new is below. */
  readonly showJump = signal(false);

  constructor(
    private readonly box: () => (ScrollBox & { scrollTo?: (o: ScrollToOptions) => void }) | null,
  ) {}

  /** Call on every scroll event of the transcript. */
  onScroll(running: boolean): void {
    const b = this.box();
    if (!b) return;
    const near = nearBottom(b);
    this.following.set(near);
    this.showJump.set(!near && running);
  }

  /** Call after content grew (once per frame batch). Follows when the reader is at the end. */
  afterGrow(running: boolean): void {
    const b = this.box();
    if (!b) return;
    if (this.following()) {
      this.toEnd(false);
      this.showJump.set(false);
    } else {
      this.showJump.set(running || this.showJump());
    }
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
