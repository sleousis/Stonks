import { ChangeDetectionStrategy, Component, inject, resource, signal } from '@angular/core';

import { BusyButton } from '../../shared/ui/busy-button';
import type { FailedDeliveryView } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { formatAgo } from '../../core/format/format';
import { ApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';

const CHANNELS: Readonly<Record<string, string>> = {
  webpush: msg('Push'),
  email: msg('Email'),
  webhook: msg('Webhook'),
  telegram: 'Telegram',
};

/** Rows shown before "Show all". */
const SHOWN = 5;

/**
 * Messages a channel could not deliver after every retry, with Send again
 * (REQ-NOTIF-OPS-7). Nothing shows while there are none: it is not a setting
 * to look for, only something to fix.
 */
@Component({
  selector: 'app-failed-deliveries',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, PrivateTextPipe],
  template: `
    @if (items().length > 0) {
      <section class="panel" aria-labelledby="failed-title">
        <div class="panel-head">
          <h3 id="failed-title">{{ 'Not delivered' | t }}</h3>
        </div>
        <p class="lead">
          {{
            'These did not reach you, even after several tries. Fix the channel, then send one again.'
              | t
          }}
        </p>
        <ul>
          @for (f of shown(); track f.id) {
            <li>
              <div class="text">
                <p class="name">{{ f.title | t | privateText }}</p>
                <p class="facts muted">{{ channel(f) | t }} · {{ ago(f.failed_at) }}</p>
              </div>
              <button
                type="button"
                class="btn btn-tertiary"
                [appBusy]="sending() !== null"
                (click)="resend(f)"
              >
                {{ 'Send again' | t }}<span class="visually-hidden">: {{ f.title | t }}</span>
              </button>
            </li>
          }
        </ul>
        @if (!all() && items().length > shown().length) {
          <button type="button" class="btn btn-tertiary" (click)="all.set(true)">
            {{ 'Show all {count}' | t: { count: items().length } }}
          </button>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host:empty {
      display: none;
    }
    .lead {
      max-width: var(--measure);
      padding: var(--space-4) 0 var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-sm);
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
      gap: var(--space-2) var(--space-3);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .text {
      flex: 1 1 14rem;
      min-width: 0;
    }
    .name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .facts {
      font-size: var(--text-xs);
    }
  `,
})
export class FailedDeliveries {
  private readonly api = inject(NotificationsService);
  private readonly toasts = inject(ToastService);

  private readonly failed = resource({ loader: () => this.api.failed() });
  protected readonly all = signal(false);
  protected readonly sending = signal<number | null>(null);

  /** A list that did not load shows nothing: the settings around it still work. */
  protected items(): FailedDeliveryView[] {
    return this.failed.hasValue() ? this.failed.value() : [];
  }

  protected shown(): FailedDeliveryView[] {
    return this.all() ? this.items() : this.items().slice(0, SHOWN);
  }

  protected channel(f: FailedDeliveryView): string {
    return CHANNELS[f.channel] ?? f.channel;
  }

  protected ago(value: string): string {
    return formatAgo(value);
  }

  protected async resend(f: FailedDeliveryView): Promise<void> {
    this.sending.set(f.id);
    try {
      await this.api.resend(f.id);
      this.toasts.success(t('On its way again. It arrives within a minute.'));
      this.failed.reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        this.toasts.error(t('You can send one again each minute. Try again shortly.'));
      } else {
        this.toasts.error(
          err instanceof Error ? err.message : t('Could not send it again. Try again in a minute.'),
        );
      }
    } finally {
      this.sending.set(null);
    }
  }
}
