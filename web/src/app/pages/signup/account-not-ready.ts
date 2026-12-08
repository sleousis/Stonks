import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { ResendButton } from './resend-button';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { COPY } from './signup-copy';

/** The two sign-in answers that come only after a correct password (5.2). */
export type NotReadyCode = 'email_unverified' | 'awaiting_approval';

export function isNotReady(code: string | null): code is NotReadyCode {
  return code === 'email_unverified' || code === 'awaiting_approval';
}

/**
 * Shown on the sign-in ticket instead of an error when the password was
 * right but the account cannot sign in yet: the email is not confirmed
 * (D15, with "Send the link again"), or an admin has not approved it (D16).
 * No session is opened either way.
 */
@Component({
  selector: 'app-account-not-ready',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ResendButton, TranslatePipe],
  template: `
    <div class="callout" data-tone="warn" role="alert">
      <p class="callout-title">{{ title() | t }}</p>
      <p>{{ body() | t }}</p>
    </div>
    @if (code() === 'email_unverified') {
      <app-resend-button [email]="email()" [text]="resendText" />
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-3);
    }
    .callout {
      font-size: var(--text-sm);
    }
  `,
})
export class AccountNotReady {
  readonly code = input.required<NotReadyCode>();
  readonly email = input<string | null>(null);

  protected readonly resendText = COPY.D15.action;
  protected readonly title = computed(() =>
    this.code() === 'email_unverified' ? msg('Confirm your email') : msg('Waiting for approval'),
  );
  protected readonly body = computed(() =>
    this.code() === 'email_unverified' ? COPY.D15.body : COPY.D16,
  );
}
