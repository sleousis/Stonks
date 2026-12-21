/**
 * Keeps the reader's place when the transcript changes size (CHAT-PHONE-15).
 *
 * Rotating the phone, a split-screen resize or the keyboard opening changes
 * the transcript's width or height, so every message wraps again and the same
 * scrollTop shows a different message. On each scroll the page notes the
 * first message still on screen and how far its top sits from the top of the
 * transcript. After a resize it scrolls so that message sits there again.
 * The browser's own scroll anchoring does not cover a change of the
 * scroller's own size on every phone browser, so this does not rely on it.
 */
export class ReadingAnchor {
  private key: string | null = null;
  private offset = 0;

  constructor(private readonly box: () => HTMLElement | null) {}

  /** Note the first message on screen. Call on scroll. */
  note(): void {
    const box = this.box();
    if (!box) return;
    const items = box.querySelectorAll<HTMLElement>('[data-key]');
    if (!items.length) {
      this.key = null;
      return;
    }
    const top = box.getBoundingClientRect().top;
    // Messages stack top to bottom: find the first whose bottom is below the top edge.
    let lo = 0;
    let hi = items.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (items[mid].getBoundingClientRect().bottom > top) hi = mid;
      else lo = mid + 1;
    }
    this.key = items[lo].getAttribute('data-key');
    this.offset = items[lo].getBoundingClientRect().top - top;
  }

  /** Put the noted message back where it was. Call after a resize. */
  restore(): void {
    const box = this.box();
    if (!box || this.key === null) return;
    const el = [...box.querySelectorAll<HTMLElement>('[data-key]')].find(
      (x) => x.getAttribute('data-key') === this.key,
    );
    if (!el) return;
    const delta = el.getBoundingClientRect().top - box.getBoundingClientRect().top - this.offset;
    if (Math.abs(delta) >= 1) box.scrollTop += delta;
  }
}
