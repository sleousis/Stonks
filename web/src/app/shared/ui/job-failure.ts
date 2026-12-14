import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AdminDetail } from './admin-detail';

/**
 * How a failed job or run ended: the plain message everyone reads, and for
 * admins the raw error under a Details disclosure. The server only sends
 * the raw error to admins, and the fold hides it from everyone else as well.
 *
 *   <app-job-failure [text]="h.error()" [detail]="h.errorDetail()" />
 */
@Component({
  selector: 'app-job-failure',
  imports: [AdminDetail, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="job-error" [attr.role]="live() ? 'alert' : null">
      <p class="error">{{ text() | t }}</p>
      <app-admin-detail [text]="detail()" [label]="details" />
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .job-error {
      display: grid;
      gap: var(--space-2);
      overflow-wrap: anywhere;
    }
    .error {
      margin: 0;
      font-size: var(--text-sm);
      color: var(--down);
    }
  `,
})
export class JobFailure {
  /** The plain message, shown to everyone. */
  readonly text = input.required<string>();
  /** The raw error, shown to admins only. */
  readonly detail = input<string | null | undefined>(null);
  /** Announce it as it happens (a job that just failed). False on a page
   *  that shows a past failure. */
  readonly live = input(true);
  protected readonly details = msg('Details');
}
