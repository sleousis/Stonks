import { ChangeDetectionStrategy, Component, inject, resource, signal } from '@angular/core';

import type { DeliveryView } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { formatAgo } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';

const CHANNELS: Readonly<Record<string, string>> = {
  webpush: msg('Push'),
  email: msg('Email'),
  webhook: msg('Webhook'),
  telegram: 'Telegram',
};

/** Each status in plain words. */
const STATUSES: Readonly<Record<string, string>> = {
  pending: msg('Waiting'),
  deferred: msg('Held'),
  sending: msg('Sending'),
  failed: msg('Trying again'),
  sent: msg('Delivered'),
  dead: msg('Not delivered'),
  cancelled: msg('Not sent'),
  expired: msg('Too old to send'),
  skipped: msg('Not sent'),
};

/** Rows shown before "Show all". */
const SHOWN = 10;

/**
 * Every message sent or queued to the person's channels in the last 30 days,
 * with its status, tries and why it did not go (REQ-NOTIF-DELIV-14). Closed
 * by default: it answers "did that alert reach my phone?" when asked.
 */
@Component({
  selector: 'app-delivery-history',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PrivateTextPipe],
  template: `
    @if (items().length > 0) {
      <details class="panel">
        <summary>
          <h3>{{ 'Delivery history' | t }}</h3>
          <span class="muted">{{ 'The last 30 days' | t }}</span>
        </summary>
        <ul>
          @for (d of shown(); track d.id) {
            <li>
              <p class="name">{{ d.title | t | privateText }}</p>
              <p class="facts muted">
                {{ channel(d) | t }} · {{ status(d) | t }} · {{ ago(d) }}
                @if (d.attempts > 1) {
                  · {{ 'Tries: {n}' | t: { n: d.attempts } }}
                }
              </p>
              @if (d.reason) {
                <p class="reason">{{ d.reason | t }}</p>
              }
            </li>
          }
        </ul>
        @if (!all() && items().length > shown().length) {
          <button type="button" class="btn btn-tertiary" (click)="all.set(true)">
            {{ 'Show all {count}' | t: { count: items().length } }}
          </button>
        }
      </details>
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
    summary {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-3);
      min-height: 44px;
      padding: var(--space-2) 0;
      cursor: pointer;
    }
    summary h3 {
      display: inline;
    }
    summary .muted {
      font-size: var(--text-sm);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
      min-width: 0;
    }
    .name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .facts,
    .reason {
      font-size: var(--text-xs);
    }
    .reason {
      color: var(--ink-2);
    }
  `,
})
export class DeliveryHistory {
  private readonly api = inject(NotificationsService);

  private readonly list = resource({ loader: () => this.api.deliveries() });
  protected readonly all = signal(false);

  /** A list that did not load shows nothing: the settings around it still work. */
  protected items(): DeliveryView[] {
    return this.list.hasValue() ? this.list.value() : [];
  }

  protected shown(): DeliveryView[] {
    return this.all() ? this.items() : this.items().slice(0, SHOWN);
  }

  protected channel(d: DeliveryView): string {
    return CHANNELS[d.channel] ?? d.channel;
  }

  protected status(d: DeliveryView): string {
    return STATUSES[d.status] ?? d.status;
  }

  protected ago(d: DeliveryView): string {
    return formatAgo(d.ended_at ?? d.created_at);
  }
}
