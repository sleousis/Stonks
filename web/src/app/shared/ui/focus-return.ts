import { DOCUMENT, Injectable, inject } from '@angular/core';

/** How long a sheet waits for its busy opener before it gives up on returning focus. */
export const FOCUS_WAIT_MS = 60_000;

const CONTROL = 'a[href], button, input, select, textarea, summary, [tabindex]';

/**
 * Finds the control that opened a sheet and gives it focus back (WCAG 2.4.3).
 *
 * Two cases the browser leaves open. A button that goes busy (disabled) while
 * its request runs loses focus before the step-up prompt opens, and is still
 * disabled when the prompt closes. And Safari never focuses a clicked button.
 * So the last control focused or clicked is remembered, and a disabled one
 * gets focus once it is enabled again, unless the person moved on.
 */
@Injectable({ providedIn: 'root' })
export class FocusReturn {
  private readonly document = inject(DOCUMENT);
  private last: HTMLElement | null = null;

  constructor() {
    this.document.addEventListener('focusin', (e) => this.remember(e.target), true);
    this.document.addEventListener('click', (e) => this.remember(e.target), true);
  }

  /** The control in use outside `sheet`: the focused one, else the last one used. */
  opener(sheet: HTMLElement): HTMLElement | null {
    const active = this.document.activeElement;
    const found = active instanceof HTMLElement && !this.isNowhere(active) ? active : this.last;
    return found && !sheet.contains(found) ? found : null;
  }

  /** Focus `opener`, now or as soon as it is enabled again. */
  restore(opener: HTMLElement | null): void {
    if (!opener?.isConnected) return;
    this.last = opener;
    opener.focus();
    if (this.document.activeElement === opener || !opener.matches(':disabled')) return;
    const observer = new MutationObserver(() => {
      if (opener.matches(':disabled')) return;
      stop();
      if (opener.isConnected && this.isNowhere(this.document.activeElement)) opener.focus();
    });
    const timer = setTimeout(() => stop(), FOCUS_WAIT_MS);
    const stop = () => {
      observer.disconnect();
      clearTimeout(timer);
    };
    observer.observe(opener, { attributes: true, attributeFilter: ['disabled'] });
  }

  private remember(target: EventTarget | null): void {
    this.last = target instanceof Element ? target.closest<HTMLElement>(CONTROL) : null;
  }

  private isNowhere(el: Element | null): boolean {
    return !el || el === this.document.body || el === this.document.documentElement;
  }
}
