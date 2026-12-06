export type FrameScheduler = (cb: () => void) => () => void;

/** requestAnimationFrame with a cancel, falling back to a 16 ms timer when hidden or absent. */
export const animationFrame: FrameScheduler = (cb) => {
  if (
    typeof requestAnimationFrame === 'function' &&
    typeof document !== 'undefined' &&
    !document.hidden
  ) {
    const id = requestAnimationFrame(() => cb());
    return () => cancelAnimationFrame(id);
  }
  const id = setTimeout(cb, 16);
  return () => clearTimeout(id);
};

/**
 * Collects stream events as they arrive and hands them over at most once per
 * animation frame (CHAT-STREAM-1, spec S9). Nothing is dropped: every pushed
 * item reaches `apply` in order, in one batch per frame.
 */
export class FrameBatcher<T> {
  private buffer: T[] = [];
  private cancel: (() => void) | null = null;
  private scheduled = false;

  constructor(
    private readonly apply: (items: readonly T[]) => void,
    private readonly schedule: FrameScheduler = animationFrame,
  ) {}

  push(item: T): void {
    this.buffer.push(item);
    if (this.scheduled) return;
    this.scheduled = true;
    const cancel = this.schedule(() => this.flush());
    // A synchronous scheduler has already flushed: keep no stale cancel.
    this.cancel = this.scheduled ? cancel : null;
  }

  /** Apply everything now (end of stream, tests). */
  flush(): void {
    this.cancel?.();
    this.cancel = null;
    this.scheduled = false;
    if (!this.buffer.length) return;
    const items = this.buffer;
    this.buffer = [];
    this.apply(items);
  }

  dispose(): void {
    this.cancel?.();
    this.cancel = null;
    this.scheduled = false;
    this.buffer = [];
  }
}
