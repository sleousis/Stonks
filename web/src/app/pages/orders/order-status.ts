import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { OrderView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { brokerWords } from '../../shared/broker-words';
import { StatusPill, type PillTone } from '../../shared/ui/status-pill';

export interface OrderStatusView {
  /** The raw state (or status), for the pill's data attribute and filters. */
  status: string;
  label: string;
  tone: PillTone;
  /** Why the broker or the trading run refused the order, when it said. */
  reason: string | null;
  /** What an unsettled state means for the trader, in plain words. */
  note: string | null;
}

interface StateWords {
  label: string;
  tone: PillTone;
  /** Shown under the pill for states that need a word of explanation. */
  note?: string;
}

/**
 * Every fine order state (`orders.state`) in plain words. The coarse
 * `status` shares the words of its values.
 */
export const ORDER_STATES: Record<string, StateWords> = {
  pending: { label: msg('Pending'), tone: 'progress' },
  submitted: {
    label: msg('Sent'),
    tone: 'progress',
    note: msg('Sent to the broker, not confirmed yet.'),
  },
  accepted: {
    label: msg('Working'),
    tone: 'progress',
    note: msg('The broker has the order and it is waiting to fill.'),
  },
  partially_filled: { label: msg('Partially filled'), tone: 'warn' },
  filled: { label: msg('Filled'), tone: 'positive' },
  pending_cancel: {
    label: msg('Cancelling'),
    tone: 'warn',
    note: msg('Cancel sent. It can still fill until the broker confirms.'),
  },
  cancelled: { label: msg('Cancelled'), tone: 'neutral' },
  expired: {
    label: msg('Expired'),
    tone: 'neutral',
    note: msg('The order ran out of time without filling.'),
  },
  rejected: { label: msg('Rejected'), tone: 'negative' },
  unknown: {
    label: msg('Outcome unknown'),
    tone: 'warn',
    note: msg(
      'The broker did not answer in time. Nothing is sent again until Stonks finds the order at the broker.',
    ),
  },
};

/**
 * The orders filter (F130): four plain groups, each a set of coarse
 * statuses the API matches together (`status=pending,submitted,...`).
 */
export const ORDER_STATUS_OPTIONS = [
  {
    value: 'working',
    label: msg('Working'),
    statuses: ['pending', 'submitted', 'partially_filled'],
  },
  { value: 'filled', label: msg('Filled'), statuses: ['filled'] },
  {
    value: 'not_filled',
    label: msg('Not filled'),
    statuses: ['rejected', 'cancelled', 'expired'],
  },
] as const;

/**
 * The API's `status` for a filter value: a group's statuses comma
 * separated, or the value itself (an older link with one raw status).
 */
export function statusQuery(value: string | null | undefined): string | null {
  if (!value) return null;
  const group = ORDER_STATUS_OPTIONS.find((o) => o.value === value);
  return group ? group.statuses.join(',') : value;
}

/**
 * Maps an order's state (the fine `state` when the ledger has one, else its
 * `status`) and the recorded reason to what the pill shows. Values the
 * console does not know keep their text and a neutral tone.
 */
export function orderStatusView(
  status: string | null | undefined,
  reason?: string | null,
  state?: string | null,
): OrderStatusView {
  const key = (state || status || '').toLowerCase();
  const known = ORDER_STATES[key];
  const label = known ? t(known.label) : key ? key.replace(/_/g, ' ') : t('No status');
  const text = brokerWords(reason);
  return {
    status: key || 'none',
    label,
    tone: known?.tone ?? 'neutral',
    // Only a refusal needs its reason on screen; a filled order's note is noise.
    reason: key === 'rejected' || key === 'cancelled' || key === 'expired' ? text : null,
    note: known?.note ? t(known.note) : null,
  };
}

/** A stop order in plain words: what it is and when it trades. */
export interface StopWords {
  /** "Protective stop" or "Stop order". */
  label: string;
  /** When it trades, e.g. "Sells if the price falls to $90.50." */
  trigger: string;
  /** How long it lasts, for a protective stop. */
  lasts: string | null;
}

/** Plain words for a stop order, or null for any other order. */
export function stopWords(
  order: Pick<OrderView, 'side' | 'stop_price' | 'protective' | 'order_type'>,
  money: (value: number) => string,
): StopWords | null {
  const isStop = order.order_type === 'stop' || order.order_type === 'stop_limit';
  if (!isStop && !order.protective) return null;
  const at = order.stop_price != null ? money(order.stop_price) : null;
  const trigger =
    at === null
      ? t('Trades when the price reaches its stop.')
      : order.side === 'sell'
        ? t('Sells if the price falls to {price}.', { price: at })
        : t('Buys back if the price rises to {price}.', { price: at });
  return order.protective
    ? {
        label: t('Protective stop'),
        trigger,
        lasts: t('Works at the broker until the position closes, and follows its size.'),
      }
    : { label: t('Stop order'), trigger, lasts: null };
}

/** Why the ledger says the order ended in its status (`status_reason`). */
export function orderReason(order: OrderView): string | null {
  return order.status_reason ?? null;
}

/**
 * Order state pill plus, underneath, the rejection reason or what the state
 * means, so it is on screen (not hidden in a tooltip) on every device. The
 * fine `state` wins over `status` when the ledger has one.
 *
 *   <app-order-status [status]="o.status" [state]="o.state" [reason]="reason(o)" />
 */
@Component({
  selector: 'app-order-status',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, TranslatePipe],
  template: `
    <app-status-pill [status]="view().status" [label]="view().label" [tone]="view().tone" />
    @if (view().reason; as reason) {
      <span class="reason"
        ><span class="visually-hidden">{{ 'Reason:' | t }} </span>{{ reason }}</span
      >
    } @else if (showNote() && view().note) {
      <span class="note">{{ view().note }}</span>
    }
  `,
  styles: `
    :host {
      display: inline-grid;
      justify-items: start;
      gap: 2px;
      min-width: 0;
    }
    /* A second line under the pill: 12px, wrapping inside the column. */
    .reason,
    .note {
      max-width: 44ch;
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
      line-height: 1.35;
      overflow-wrap: anywhere;
      white-space: normal;
    }
    .reason {
      color: var(--down);
    }
    .note {
      color: var(--muted);
    }
  `,
})
export class OrderStatus {
  readonly status = input.required<string | null | undefined>();
  /** The fine order state; null on older orders, which only have a status. */
  readonly state = input<string | null | undefined>(null);
  readonly reason = input<string | null>(null);
  /** Off in compact lists, where only the pill fits. */
  readonly showNote = input(true);
  protected readonly view = computed(() =>
    orderStatusView(this.status(), this.reason(), this.state()),
  );
}
