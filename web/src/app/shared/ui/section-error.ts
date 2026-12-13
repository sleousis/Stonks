import { ChangeDetectionStrategy, Component, inject, input, output } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { RELOAD_PAGE } from '../../core/pwa/app-update.service';

/**
 * What a broken section shows in its own place, while the shell and the
 * other sections go on (REQ-UX-RESIL-3). Put it in the `@error` block of an
 * `@boundary`; Try again, or opening another page, shows the section anew.
 * The error itself goes to the log (`ConsoleErrorHandler`).
 *
 *   @boundary {
 *     <app-holdings-section />
 *   } @error (let again = $reset) {
 *     <app-section-error (again)="again()" />
 *   }
 *
 * `place="page"` is for the whole page, `place="chip"` for a small control in
 * the chrome: one button, with its words for screen readers.
 */
@Component({
  selector: 'app-section-error',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  host: { '[attr.data-place]': 'place()' },
  template: `
    @if (place() === 'chip') {
      <button
        type="button"
        class="chip"
        [attr.aria-label]="'This part stopped working. Try again' | t"
        [attr.title]="'This part stopped working. Try again' | t"
        (click)="again.emit()"
      >
        !
      </button>
    } @else {
      <div class="callout" data-tone="error" role="alert">
        <p class="title">
          {{
            place() === 'page'
              ? ('This page stopped working' | t)
              : ('This part of the page stopped working' | t)
          }}
        </p>
        <p>
          {{
            'The rest of the console still works. Try again, or reload the page if it stays like this.'
              | t
          }}
        </p>
        <p class="actions">
          <button type="button" class="btn" (click)="again.emit()">{{ 'Try again' | t }}</button>
          <button type="button" class="btn btn-ghost" (click)="reload()">
            {{ 'Reload the page' | t }}
          </button>
        </p>
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host([data-place='chip']) {
      display: inline-flex;
    }
    .callout {
      display: grid;
      gap: var(--space-2);
    }
    p {
      margin: 0;
    }
    .title {
      font-weight: var(--weight-semibold);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .chip {
      min-width: var(--touch-min);
      min-height: var(--touch-min);
      border: 1px solid currentColor;
      border-radius: var(--r-ctl);
      background: none;
      color: inherit;
      font: inherit;
      font-weight: var(--weight-bold);
      cursor: pointer;
    }
  `,
})
export class SectionError {
  readonly place = input<'section' | 'page' | 'chip'>('section');
  /** Show the section again: call the boundary's `$reset`. */
  readonly again = output<void>();
  protected readonly reload = inject(RELOAD_PAGE);

  constructor() {
    inject(Router)
      .events.pipe(
        filter((e) => e instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe(() => this.again.emit());
  }
}
