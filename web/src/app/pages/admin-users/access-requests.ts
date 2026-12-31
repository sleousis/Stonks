import { ChangeDetectionStrategy, Component, inject, output, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { AccessRequestsService } from '../../api/access-requests.service';
import type { WaitingRequestView } from '../../api/models';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ErrorState } from '../../shared/ui/states';
import { PersonActions } from './person-actions';

/**
 * People, above the list: viewers who ask to trade (REQ-UX-ROLE-10). Make
 * trader is the same role change as in the list, so it asks for a fresh
 * code. Decline needs a reason the person reads. Nothing shows while nobody
 * waits.
 */
@Component({
  selector: 'app-access-requests',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, RouterLink, ErrorState, TranslatePipe],
  template: `
    @if (waiting.error(); as err) {
      <app-error-state
        [title]="'Could not load who asks for trader access' | t"
        [error]="err"
        (retry)="waiting.reload()"
      />
    } @else if (waiting.hasValue() && waiting.value().length) {
      <section class="page-section asks" aria-labelledby="asks-title">
        <div class="section-head">
          <h2 id="asks-title">
            {{ 'Asking for trader access' | t }}
            <span class="count num">{{ waiting.value().length }}</span>
          </h2>
        </div>
        <ul>
          @for (r of waiting.value(); track r.id) {
            <li>
              <span class="who">
                <a [routerLink]="['/admin/users', r.user_id]">{{ r.display_name }}</a>
                <time class="muted" [attr.datetime]="r.sent_at" [title]="full(r.sent_at)">{{
                  ago(r.sent_at)
                }}</time>
              </span>
              <span class="actions">
                <button
                  type="button"
                  class="btn btn-primary"
                  [appBusy]="actions.busy() === r.user_id"
                  [attr.aria-label]="'Make trader: {name}' | t: { name: r.display_name }"
                  (click)="grant(r)"
                >
                  {{ 'Make trader' | t }}
                </button>
                <button
                  type="button"
                  class="btn"
                  [appBusy]="actions.busy() === r.user_id"
                  [attr.aria-label]="'Decline {name}' | t: { name: r.display_name }"
                  (click)="decline(r)"
                >
                  {{ 'Decline…' | t }}
                </button>
              </span>
            </li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .who {
      display: grid;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .btn {
      min-height: var(--touch-min);
    }
  `,
})
export class AccessRequests {
  private readonly api = inject(AccessRequestsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  protected readonly actions = inject(PersonActions);

  /** A person's role changed: the list under this reads again. */
  readonly changed = output<void>();
  protected readonly waiting = resource({ loader: () => this.api.waiting() });
  protected readonly ago = formatAgo;
  protected readonly full = formatDateTime;

  protected async grant(r: WaitingRequestView): Promise<void> {
    // Only viewers wait here. The sign-in facts play no part in a role change.
    const person = {
      id: r.user_id,
      display_name: r.display_name,
      role: 'viewer',
      status: 'active',
      mfa_enrolled: true,
    } as const;
    await this.actions.changeRole(person, 'trader', () => {
      this.waiting.reload();
      this.changed.emit();
    });
  }

  protected async decline(r: WaitingRequestView): Promise<void> {
    const reason = await this.confirm.confirmWithReason({
      title: t('Decline {name}?', { name: r.display_name }),
      message: t('They stay a viewer and can ask again a week after they asked.'),
      confirmLabel: t('Decline'),
      reason: { label: msg('Reason'), hint: msg('They read it in their profile.') },
    });
    if (reason === null) return;
    try {
      await this.api.decline(r.id, reason.trim());
      this.toasts.success(t('Declined. {name} is told why.', { name: r.display_name }));
    } catch {
      // The error interceptor already showed the API's message.
    }
    this.waiting.reload();
  }
}
