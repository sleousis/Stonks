import { DestroyRef, Directive, inject, output } from '@angular/core';

/** How long a finger rests on a message before its actions open (CHAT-PHONE-8). */
export const LONG_PRESS_MS = 500;
/** A finger that moves further than this is scrolling, not pressing. */
export const MOVE_SLOP_PX = 10;

/**
 * A long press with a finger (CHAT-PHONE-8). A mouse and a pen keep their
 * own right click and text selection. Android also sends a context menu
 * event for a long press: it opens the same actions once, and the browser's
 * own menu stays shut. Every long press has a visible button that does the
 * same (CHAT-PHONE-13, WCAG 2.5.7), so this is only a shortcut.
 */
@Directive({
  selector: '[appLongPress]',
  host: {
    '(pointerdown)': 'down($event)',
    '(pointermove)': 'move($event)',
    '(pointerup)': 'stop()',
    '(pointercancel)': 'stop()',
    '(contextmenu)': 'menu($event)',
  },
})
export class LongPress {
  readonly appLongPress = output<void>();

  private timer: ReturnType<typeof setTimeout> | null = null;
  private touch = false;
  private fired = false;
  private x = 0;
  private y = 0;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.stop());
  }

  protected down(e: PointerEvent): void {
    this.stop();
    this.touch = e.pointerType === 'touch';
    this.fired = false;
    if (!this.touch) return;
    this.x = e.clientX;
    this.y = e.clientY;
    this.timer = setTimeout(() => this.fire(), LONG_PRESS_MS);
  }

  protected move(e: PointerEvent): void {
    if (this.timer === null) return;
    if (Math.hypot(e.clientX - this.x, e.clientY - this.y) > MOVE_SLOP_PX) this.stop();
  }

  protected menu(e: Event): void {
    if (!this.touch) return;
    e.preventDefault();
    this.fire();
  }

  protected stop(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  private fire(): void {
    this.stop();
    if (this.fired) return;
    this.fired = true;
    this.appLongPress.emit();
  }
}
