import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';

import { moneyHidden } from '../format/format';
import { flagCodec, readStored, writeStored } from '../storage/stored';

export const PRIVACY_STORAGE_KEY = 'stonks.privacy';
const CODEC = flagCodec('on');

/**
 * Privacy mode (roadmap 23.17): one switch hides every money amount in the
 * console. Percentages stay, so a person can still read how a book is doing
 * while sharing a screen.
 *
 * - `formatMoney` (and the money pipe, tables, tiles and chart axes that use
 *   it) shows a mask while it is on.
 * - `html[data-privacy="on"]` lets a page blur a figure it formats itself:
 *   give the element the `money` class.
 * - Text others write (toasts, notifications) goes through the `privateText`
 *   pipe, and the tab title through `PrivateTitle`, so amounts in them are
 *   masked too (REQ-UX-SEC-5).
 * - `html[data-covered]` blanks the page while the app is in the background,
 *   so the app switcher's preview on a phone shows no figure at all.
 * - The choice is per device (localStorage), not per account, so hiding
 *   amounts on a laptop in a café leaves the desk screen alone.
 *
 * Toggled by the eye button in the top bar and sidebar, the palette, the
 * `h` key and Alt+Shift+H.
 */
@Injectable({ providedIn: 'root' })
export class PrivacyService {
  private readonly doc = inject(DOCUMENT);
  private readonly state = signal(readHidden());
  private touch = false;

  /** True while money amounts are hidden. */
  readonly hidden = this.state.asReadonly();

  constructor() {
    this.apply(this.state());
    // moneyHidden and the html attribute outlive this service. When its
    // injector goes (an app torn down, a test reset) show money again, so
    // the mask never carries into whatever renders next with no service.
    const destroyRef = inject(DestroyRef);
    destroyRef.onDestroy(() => this.apply(false));
    this.coverInBackground(destroyRef);
  }

  toggle(): void {
    this.set(!this.state());
  }

  set(hidden: boolean): void {
    this.state.set(hidden);
    this.apply(hidden);
    // Storage blocked: the choice still applies for this page view.
    writeStored(PRIVACY_STORAGE_KEY, hidden, CODEC, 'local', { removeWhen: (h) => !h });
  }

  /**
   * A phone takes its app switcher picture when the page loses focus or goes
   * to the background. Blank the page at that moment, and show it again on
   * return.
   */
  private coverInBackground(destroyRef: DestroyRef): void {
    const view = this.doc.defaultView;
    const touch = view?.matchMedia?.('(pointer: coarse)').matches ?? false;
    const update = () => this.cover();
    // Losing focus alone covers on touch screens only: on a desktop a second
    // window beside the console is no reason to blank it.
    const events: readonly (readonly [EventTarget | null | undefined, string])[] = [
      [this.doc, 'visibilitychange'],
      [view, 'pagehide'],
      [view, 'pageshow'],
      ...(touch
        ? ([
            [view, 'blur'],
            [view, 'focus'],
          ] as const)
        : []),
    ];
    this.touch = touch;
    for (const [target, name] of events) target?.addEventListener(name, update);
    destroyRef.onDestroy(() => {
      for (const [target, name] of events) target?.removeEventListener(name, update);
    });
  }

  private cover(): void {
    const away = this.doc.visibilityState === 'hidden' || (this.touch && !this.doc.hasFocus());
    const root = this.doc.documentElement;
    if (away && this.state()) root.dataset['covered'] = '';
    else delete root.dataset['covered'];
  }

  private apply(hidden: boolean): void {
    moneyHidden.set(hidden);
    const root = this.doc.documentElement;
    if (hidden) root.dataset['privacy'] = 'on';
    else {
      delete root.dataset['privacy'];
      delete root.dataset['covered'];
    }
  }
}

function readHidden(): boolean {
  return readStored(PRIVACY_STORAGE_KEY, CODEC, false);
}
