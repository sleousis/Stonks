import { DOCUMENT } from '@angular/common';
import { EnvironmentInjector, Injectable, afterNextRender, inject } from '@angular/core';

const FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex]';

/**
 * Gives the focus a new place when the control a person used goes away: a
 * deleted row, a form that closes after it saved, a panel its retry replaced
 * (WCAG 2.4.3). Call it right after the change; it waits for the next render.
 *
 *   this.rows.update((r) => r.filter((x) => x !== row));
 *   this.moveFocus.to(() => this.heading()?.nativeElement);
 *
 * It only acts when the focus was lost. Someone who moved on, or whose
 * control is still there, keeps their place. Where the control itself waits
 * for an answer, use `[appBusy]` instead: nothing has to move then.
 */
@Injectable({ providedIn: 'root' })
export class MoveFocus {
  private readonly doc = inject(DOCUMENT);
  private readonly injector = inject(EnvironmentInjector);

  /** Focus what `find` returns once the page is drawn. Without one, the page's title. */
  to(find: () => HTMLElement | null | undefined = () => null): void {
    afterNextRender(
      {
        read: () => {
          if (!this.lost()) return;
          const target = find() ?? this.doc.querySelector<HTMLElement>('main h1');
          if (target) this.focus(target);
        },
      },
      { injector: this.injector },
    );
  }

  private lost(): boolean {
    const active = this.doc.activeElement;
    return !active || active === this.doc.body || active === this.doc.documentElement;
  }

  /** A heading or a list takes the focus only for this visit, so Tab never stops there later. */
  private focus(target: HTMLElement): void {
    if (!target.matches(FOCUSABLE)) {
      target.setAttribute('tabindex', '-1');
      target.addEventListener('blur', () => target.removeAttribute('tabindex'), { once: true });
    }
    target.focus();
  }
}
