import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, type Signal, inject, linkedSignal, signal } from '@angular/core';

/** A tap's click comes a little after the finger lifts. */
export const PRESS_TAIL_MS = 100;

/**
 * A mouse button or a finger is down. A line that pushes the page down while
 * someone presses a button moves the button away from under them, and the
 * browser then drops the click. `hold()` keeps such a line as it is until the
 * press is over (REQ-UX-PAGE-8).
 */
@Injectable({ providedIn: 'root' })
export class PressService {
  private readonly down = signal(false);
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    const doc = inject(DOCUMENT);
    const press = () => {
      clearTimeout(this.timer);
      this.down.set(true);
    };
    const lift = () => {
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.down.set(false), PRESS_TAIL_MS);
    };
    // A drag or a scroll ends in pointercancel. A button let go outside the
    // window sends nothing here, so losing the window ends the press too.
    const view = doc.defaultView;
    const on = { capture: true, passive: true };
    doc.addEventListener('pointerdown', press, on);
    doc.addEventListener('pointerup', lift, on);
    doc.addEventListener('pointercancel', lift, on);
    view?.addEventListener('blur', lift);
    inject(DestroyRef).onDestroy(() => {
      clearTimeout(this.timer);
      doc.removeEventListener('pointerdown', press, on);
      doc.removeEventListener('pointerup', lift, on);
      doc.removeEventListener('pointercancel', lift, on);
      view?.removeEventListener('blur', lift);
    });
  }

  /** `source`, except that it does not change while something is pressed. */
  hold<T>(source: () => T): Signal<T> {
    return linkedSignal<{ value: T; down: boolean }, T>({
      source: () => ({ value: source(), down: this.down() }),
      computation: (now, before) => (now.down && before ? before.value : now.value),
    }).asReadonly();
  }
}
