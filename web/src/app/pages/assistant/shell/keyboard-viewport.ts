import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';

/** Above this many pixels of lost height, the on-screen keyboard is open. */
export const KEYBOARD_MIN_PX = 120;
/** The root attribute bottom-nav.ts reads to step aside while you type. */
export const TYPING_ATTR = 'data-assistant-typing';

interface ViewportLike extends EventTarget {
  height: number;
  offsetTop: number;
}

/** Inputs a phone never opens its keyboard for: a slider, a tick or a date picker. */
const NO_KEYBOARD = ['checkbox', 'radio', 'range', 'date', 'file', 'button', 'submit'];

/** Focus in `el` opens the on-screen keyboard. */
function typedInto(el: Element | null): boolean {
  if (!el) return false;
  if (el.tagName === 'TEXTAREA') return true;
  return el.tagName === 'INPUT' && !NO_KEYBOARD.includes((el as HTMLInputElement).type);
}

/**
 * Keeps the composer above the phone keyboard (CHAT-PHONE-3). The visual
 * viewport shrinks when the keyboard opens; the difference to the layout
 * viewport is the keyboard's height. The page puts it in `--kb-inset`, so
 * the composer sits on top of the keyboard and inside the safe area, and
 * the page compacts while it is open (spec 9.8): one summary chip, no
 * footer line, the queue in one row, at most 4 composer lines, and no
 * bottom nav. Rotation and split screen only change the numbers; nothing
 * is re-created, so text, reading position and open sheets stay
 * (CHAT-PHONE-15).
 */
@Injectable()
export class KeyboardViewport {
  private readonly doc = inject(DOCUMENT);
  readonly open = signal(false);
  /** Pixels the keyboard covers at the bottom of the layout viewport. */
  readonly inset = signal(0);
  /** The composer (or any text field in the chat) has focus. */
  readonly typing = signal(false);
  private host: HTMLElement | null = null;
  private vv: ViewportLike | null = null;

  private readonly measure = () => {
    const win = this.doc.defaultView;
    if (!win || !this.vv) return;
    const lost = Math.max(0, win.innerHeight - this.vv.height - this.vv.offsetTop);
    const open = lost > KEYBOARD_MIN_PX;
    this.inset.set(open ? Math.round(lost) : 0);
    this.open.set(open);
    this.host?.style.setProperty('--kb-inset', `${this.inset()}px`);
    this.host?.toggleAttribute('data-keyboard', open);
  };

  private readonly focusIn = (e: Event) => {
    this.setTyping(typedInto(e.target as HTMLElement | null));
  };
  private readonly focusOut = () => {
    // Focus moving between two fields fires out then in: decide on the next frame.
    setTimeout(() => {
      const a = this.doc.activeElement as HTMLElement | null;
      this.setTyping(!!this.host?.contains(a) && typedInto(a));
    });
  };

  constructor() {
    inject(DestroyRef, { optional: true })?.onDestroy(() => this.detach());
  }

  attach(
    host: HTMLElement,
    viewport: ViewportLike | null = this.doc.defaultView?.visualViewport ?? null,
  ): void {
    this.detach();
    this.host = host;
    this.vv = viewport;
    this.vv?.addEventListener('resize', this.measure);
    this.vv?.addEventListener('scroll', this.measure);
    host.addEventListener('focusin', this.focusIn);
    host.addEventListener('focusout', this.focusOut);
    this.measure();
  }

  detach(): void {
    this.vv?.removeEventListener('resize', this.measure);
    this.vv?.removeEventListener('scroll', this.measure);
    this.host?.removeEventListener('focusin', this.focusIn);
    this.host?.removeEventListener('focusout', this.focusOut);
    this.setTyping(false);
    this.host = null;
    this.vv = null;
  }

  private setTyping(on: boolean): void {
    this.typing.set(on);
    this.doc.documentElement.toggleAttribute(TYPING_ATTR, on);
  }
}
