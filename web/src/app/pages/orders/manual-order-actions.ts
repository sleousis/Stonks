import {
  ChangeDetectionStrategy,
  Component,
  inject,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { ManualOrdersService } from '../../api/manual-orders.service';
import type { OrderView } from '../../api/models';
import { StepUpService } from '../../core/auth/step-up.service';
import { formatQuantity } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { ToastService } from '../../core/notify/toast.service';
import { brokerClause } from '../../shared/broker-words';
import { StatusChangeDialog } from '../../shared/ui/status-change-dialog';
import { OrderChangeSheet } from './order-change-sheet';
import { REASON_MAX, REASON_MIN } from '../../core/confirm/reason';

/** Statuses of an order that is still working at the broker (or the book). */
export const WORKING_STATUSES: ReadonlySet<string> = new Set([
  'pending',
  'submitted',
  'partially_filled',
]);

export function isWorking(order: Pick<OrderView, 'status'>): boolean {
  return WORKING_STATUSES.has(order.status);
}

/** A working order placed by hand: the only kind a person may change or cancel. */
export function canChange(order: Pick<OrderView, 'status' | 'origin'>): boolean {
  return order.origin === 'manual' && isWorking(order);
}

/**
 * Change and Cancel for orders placed by hand (F16): one place for both
 * dialogs, used by the Orders list and an order's own page. A change places
 * a new order through every check (quantity or limit); a cancel asks for a
 * reason. Real-money books ask for a fresh code first. Emits `changed`
 * after either, so the host reads the order again.
 *
 *   <app-manual-order-actions #actions (changed)="orders.reload()" />
 *   <button (click)="actions.change(order)">Change</button>
 */
@Component({
  selector: 'app-manual-order-actions',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusChangeDialog, OrderChangeSheet],
  template: `
    <app-status-change-dialog />
    <app-order-change-sheet />
  `,
})
export class ManualOrderActions {
  private readonly manual = inject(ManualOrdersService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly dialog = viewChild.required(StatusChangeDialog);
  private readonly sheet = viewChild.required(OrderChangeSheet);

  /** The order a change or cancel is working on, so its buttons wait. */
  readonly busy = signal<string | null>(null);
  /** After a change or cancel ended (well or not): read the orders again. */
  readonly changed = output<void>();

  async change(order: OrderView): Promise<void> {
    // The order's own stamp: the portfolio list may be from before a stage change.
    const { live } = order;
    if (
      live &&
      !(await this.stepUp.ensure(
        t('Change your real-money order for {ticker}.', { ticker: order.ticker }),
      ))
    ) {
      return;
    }
    const result = await this.sheet().open(order, live);
    // Read again either way: the server cancels the working order before it
    // checks the new one, so a refused change may have ended it.
    this.changed.emit();
    if (!result) return;
    if (result.status === 'rejected') {
      this.toasts.error(
        t('The new order for {ticker} was rejected: {reason}.', {
          ticker: order.ticker,
          reason: brokerClause(result.reason) ?? t('no reason given'),
        }),
        t('Order rejected'),
      );
      return;
    }
    this.toasts.success(
      t('Changed the order for {ticker}: {quantity} now.', {
        ticker: order.ticker,
        quantity: formatQuantity(result.quantity),
      }),
    );
  }

  async cancel(order: OrderView): Promise<void> {
    const body = await this.dialog().open({
      title: t('Cancel the order for {quantity} {ticker}?', {
        quantity: formatQuantity(order.quantity),
        ticker: order.ticker,
      }),
      message: t('What has filled stays filled. The rest of the order stops.'),
      confirmLabel: t('Cancel order'),
      // Red only for real money (the vocabulary's one rule).
      tone: order.live ? 'danger' : 'default',
      minReason: REASON_MIN,
      maxReason: REASON_MAX,
      reasonHint: t('Kept with the order.'),
    });
    if (!body) return;
    this.busy.set(order.client_id);
    try {
      const result = await this.manual.cancel(order.client_id, { reason: body.reason ?? '' });
      // `cancelled` says the broker took the request; the status says what
      // the order is now. Only a cancelled status means it cannot fill.
      if (result.status === 'cancelled') {
        this.toasts.success(t('Cancelled the order for {ticker}.', { ticker: order.ticker }));
      } else if (isWorking({ status: result.status as OrderView['status'] })) {
        this.toasts.info(
          result.cancelled
            ? t(
                'Asked your broker to cancel the order for {ticker}. It can still fill until the broker confirms.',
                { ticker: order.ticker },
              )
            : t('Your broker did not take the cancel. The order for {ticker} is still working.', {
                ticker: order.ticker,
              }),
        );
      } else {
        this.toasts.info(t('The order for {ticker} had already ended.', { ticker: order.ticker }));
      }
      this.changed.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }
}
