import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The last trading run when it went wrong, as Today's header says it. */
export interface LastRunProblem {
  id: string;
  /** "Fri 22:15". */
  at: string;
  /** "Failed" or "Partly done", a message key. */
  word: string;
  /** One plain sentence. */
  reason: string;
}

/**
 * The last-run line when that run failed or was only partly done
 * (REQ-UX-TODAY-11): its time and word, the plain reason and a link to it.
 */
@Component({
  selector: 'app-last-run-note',
  imports: [RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (run(); as r) {
      <p class="last-run" role="status">
        <strong>{{ 'Last trading run {at}: {word}.' | t: { at: r.at, word: r.word | t } }}</strong>
        {{ r.reason }}
        <a class="text-link" [routerLink]="['/orders/ticks', r.id]">{{ 'See the run' | t }}</a>
      </p>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    .last-run {
      margin-top: var(--space-2);
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    strong {
      color: var(--warn);
      font-weight: var(--weight-semibold);
    }
    @include bp.phone {
      .text-link {
        display: inline-flex;
        align-items: center;
        min-height: var(--touch-min);
      }
    }
  `,
})
export class LastRunNote {
  readonly run = input.required<LastRunProblem | null>();
}
