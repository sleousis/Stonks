import { DOCUMENT } from '@angular/common';
import {
  DestroyRef,
  Directive,
  ElementRef,
  Injector,
  afterNextRender,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';

/** What the person was doing on the page when it went out of sight. */
interface Place {
  focus: HTMLElement | null;
  scroll: number;
}

/**
 * Holds the routed page, and keeps it while something stands in its place
 * (REQ-UX-RESIL-1). Offline, the shell hides the page instead of removing it:
 * no old figure shows, nothing on it takes a press or a key, and what was
 * typed is still there when the network is back, with the same field in focus.
 *
 * It also knows whether someone worked on the page since it opened: typed,
 * picked or pressed something. Pages keep that in their own memory, so such a
 * page must never be built anew by the console on its own. A page someone only
 * read may be.
 *
 *   <div class="page" [appKeptPage]="offline()"><router-outlet (activate)="kept.opened()" /></div>
 */
@Directive({
  selector: '[appKeptPage]',
  exportAs: 'appKeptPage',
  host: {
    '[attr.hidden]': "hidden() ? '' : null",
    '[attr.inert]': "hidden() ? '' : null",
    '(keydown)': 'onKey($event)',
  },
})
export class KeptPage {
  /** True while the page is out of sight. */
  readonly away = input(false, { alias: 'appKeptPage' });
  protected readonly hidden = signal(false);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly doc = inject(DOCUMENT);
  private readonly injector = inject(Injector);
  private worked = false;
  private place: Place | null = null;

  constructor() {
    // Capture: a control that stops its own event still counts.
    const onUse = (event: Event) => {
      if (event.type === 'click' && isLink(event.target)) return;
      this.worked = true;
    };
    for (const type of ['input', 'change', 'click']) {
      this.host.addEventListener(type, onUse, { capture: true });
    }
    inject(DestroyRef).onDestroy(() => {
      for (const type of ['input', 'change', 'click']) {
        this.host.removeEventListener(type, onUse, { capture: true });
      }
    });
    effect(() => {
      const away = this.away();
      untracked(() => {
        if (away === this.hidden()) return;
        // Read before the page is hidden: hiding it drops the focus and the scroll.
        if (away) this.leave();
        this.hidden.set(away);
        if (!away) afterNextRender(() => this.comeBack(), { injector: this.injector });
      });
    });
  }

  /** Someone typed, picked or pressed something on this page since it opened. */
  hasWork(): boolean {
    return this.worked;
  }

  /** The router put a new page here: nothing was done on it yet. */
  opened(): void {
    this.worked = false;
    this.place = null;
  }

  /** A key the page acted on (moving a step in the Studio, say) is work too. */
  protected onKey(event: KeyboardEvent): void {
    if (event.defaultPrevented) this.worked = true;
  }

  private leave(): void {
    const active = this.doc.activeElement;
    this.place = {
      focus: active instanceof HTMLElement && this.host.contains(active) ? active : null,
      scroll: this.doc.defaultView?.scrollY ?? 0,
    };
  }

  private comeBack(): void {
    const place = this.place;
    this.place = null;
    if (!place || !this.worked) return;
    if (place.scroll) this.doc.defaultView?.scrollTo({ top: place.scroll, behavior: 'instant' });
    // Not when the person moved on to something else, like the Stop trading sheet.
    const active = this.doc.activeElement;
    const nowhere = !active || active === this.doc.body || this.host.contains(active);
    // The line about old figures moves the page down: focus brings the field into view again.
    if (nowhere && place.focus?.isConnected) place.focus.focus();
  }
}

/** A press on a link opens another page: nothing on this one changed. */
function isLink(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest('a[href]') !== null;
}
