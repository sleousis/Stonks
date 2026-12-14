import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { saysNextStep, withNextStep } from '../../core/http/next-step';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * How a failed job or run ended: the plain message everyone reads, and for
 * admins the raw error under a Details disclosure. The server only sends
 * the raw error to admins, and this hides it from everyone else as well.
 * A job that just failed also says what to do next (REQ-UX-COPY-11).
 *
 *   <app-job-failure [text]="h.error()" [detail]="h.errorDetail()" />
 */
@Component({
  selector: 'app-job-failure',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="job-error" [attr.role]="live() ? 'alert' : null">
      <p class="error">{{ message() }}</p>
      @if (shownDetail(); as d) {
        <details class="job-error-details">
          <summary>{{ 'Details' | t }}</summary>
          <code>{{ d }}</code>
        </details>
      }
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
    .job-error-details {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    summary {
      display: flex;
      align-items: center;
      min-height: var(--touch-min);
      cursor: pointer;
    }
    code {
      display: block;
      white-space: pre-wrap;
      font-size: var(--text-xs);
    }
  `,
})
export class JobFailure {
  private readonly session = inject(SessionService);
  /** The plain message, shown to everyone. */
  readonly text = input.required<string>();
  /** The raw error, shown to admins only. */
  readonly detail = input<string | null | undefined>(null);
  /** Announce it as it happens (a job that just failed). False on a page
   *  that shows a past failure. */
  readonly live = input(true);
  protected readonly message = computed(() => {
    const text = this.text();
    if (!this.live() || saysNextStep(text)) return t(text);
    return withNextStep(t(text), t('Try again. If it keeps happening, tell your admin.'));
  });
  protected readonly shownDetail = computed(() =>
    this.session.isAdmin() ? this.detail()?.trim() || null : null,
  );
}
