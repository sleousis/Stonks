import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { AuthService } from '../../api/auth.service';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { formatDateTime } from '../../core/format/format';

/**
 * A waiting reset of two-step sign-in on Profile, Security
 * (REQ-ACCT-REG-15). Someone who knew the password said the authenticator
 * and the recovery codes are lost and confirmed it by email. The reset
 * takes effect at the first sign-in after the wait, unless this signed-in
 * session cancels it. Shows nothing when no reset waits.
 */
@Component({
  selector: 'app-profile-mfa-recovery',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (dueAt(); as due) {
      <div class="callout recovery" data-tone="warning" role="alert" data-testid="mfa-recovery">
        <p>
          <strong>{{ 'A reset of your two-step sign-in is waiting.' | t }}</strong>
          {{ whenText(due) }}
        </p>
        <p>{{ 'Not you? Cancel it now and change your password.' | t }}</p>
        <button
          type="button"
          class="btn"
          [disabled]="busy()"
          [attr.aria-busy]="busy()"
          (click)="cancel()"
        >
          {{ 'Cancel the reset' | t }}
        </button>
      </div>
    }
  `,
  styles: `
    .recovery {
      display: grid;
      gap: var(--space-2);
      margin-bottom: var(--space-3);
    }
    .recovery p {
      margin: 0;
    }
    .recovery .btn {
      justify-self: start;
      min-height: 44px;
    }
  `,
})
export class ProfileMfaRecovery {
  private readonly api = inject(AuthService);
  private readonly toasts = inject(ToastService);

  protected readonly busy = signal(false);
  private readonly cancelled = signal(false);
  private readonly waiting = resource({ loader: () => this.api.mfaRecovery() });
  protected readonly dueAt = computed<string | null>(() => {
    if (this.cancelled() || !this.waiting.hasValue()) return null;
    return this.waiting.value().due_at ?? null;
  });

  protected whenText(due: string): string {
    return t('It takes effect at the first sign-in after {when}.', {
      when: formatDateTime(due),
    });
  }

  protected async cancel(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      await this.api.cancelMfaRecovery();
      this.cancelled.set(true);
      this.toasts.success(t('Reset cancelled. Your authenticator app keeps working.'));
    } catch (err) {
      this.toasts.error(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
