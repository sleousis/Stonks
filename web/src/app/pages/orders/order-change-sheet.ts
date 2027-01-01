import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import { ManualOrdersService } from '../../api/manual-orders.service';
import type { ManualOrderResult, OrderView } from '../../api/models';
import { LargeOrderService } from '../../core/confirm/large-order.service';
import { formatQuantity } from '../../core/format/format';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { Sheet } from '../../shared/ui/sheet';
import { SideTag } from '../../shared/ui/side-tag';
import { OrderRefusalPanel, type OrderRefusal, refusalOf } from './order-refusal';
import { REASON_MAX, reasonLongEnough } from '../../core/confirm/reason';

interface Open {
  order: OrderView;
  live: boolean;
  resolve: (result: ManualOrderResult | null) => void;
}

/**
 * Change a working manual order: a new quantity or limit and a reason. The
 * server cancels the working order and places the new one through every
 * check, so a refusal shows here with each rule's adjustment and the choice
 * to accept a smaller order. Resolves to the new order, or null.
 *
 *   const result = await this.sheet().open(order, live);
 */
@Component({
  selector: 'app-order-change-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, SideTag, ModeStamp, OrderRefusalPanel, TranslatePipe],
  template: `
    <app-sheet
      [open]="!!current()"
      labelledBy="change-order-title"
      describedBy="change-order-message"
      (dismiss)="close(null)"
    >
      @if (current(); as c) {
        <form class="sheet-form" novalidate (submit)="$event.preventDefault(); submit()">
          <h2 id="change-order-title">
            {{ 'Change the order for {ticker}' | t: { ticker: c.order.ticker } }}
          </h2>
          <p class="line">
            <app-side-tag [side]="c.order.side" />
            <span class="num">{{ num(c.order.quantity) }} {{ c.order.ticker }}</span>
            <app-mode-stamp [live]="c.live" />
          </p>
          <p id="change-order-message" class="sheet-message">
            {{ 'The working order is cancelled and a new one is placed through every check.' | t }}
          </p>
          <div class="field">
            <label for="co-qty">{{ 'New quantity' | t }}</label>
            <input
              id="co-qty"
              class="input num"
              type="number"
              inputmode="decimal"
              min="0"
              step="any"
              [value]="quantity()"
              [attr.aria-invalid]="tried() && !(+quantity() > 0) ? true : null"
              aria-describedby="co-reason-hint"
              (input)="quantity.set($any($event.target).value); refusal.set(null)"
            />
          </div>
          @if (c.order.asked_order_type === 'limit') {
            <div class="field">
              <label for="co-limit">{{ 'New limit price' | t }}</label>
              <input
                id="co-limit"
                class="input num"
                type="number"
                inputmode="decimal"
                min="0"
                step="any"
                [value]="limit()"
                [attr.aria-invalid]="tried() && !(+limit() > 0) ? true : null"
                aria-describedby="co-reason-hint"
                (input)="limit.set($any($event.target).value); refusal.set(null)"
              />
            </div>
          }
          <div class="field">
            <label for="co-reason"
              >{{ 'Why change it' | t }} <span class="muted">{{ '(needed)' | t }}</span></label
            >
            <textarea
              id="co-reason"
              aria-required="true"
              class="input"
              rows="2"
              [attr.maxlength]="reasonMax"
              aria-describedby="co-reason-hint"
              [value]="reason()"
              [attr.aria-invalid]="tried() && !reasonOk() ? true : null"
              (input)="reason.set($any($event.target).value)"
            ></textarea>
            <span id="co-reason-hint" class="hint" [class.error]="tried() && !valid()">
              {{ tried() && !valid() ? (problem() | t) : ('Kept with the order.' | t) }}
            </span>
          </div>
          @if (refusal(); as r) {
            <app-order-refusal [refusal]="r" [(allowReduce)]="allowReduce" />
          }
          @if (failure(); as f) {
            <p class="failure callout" data-tone="loss" role="alert">{{ f | t }}</p>
          }
          <div class="sheet-actions">
            <button type="button" class="btn" [disabled]="busy()" (click)="close(null)">
              {{ 'Keep the order' | t }}
            </button>
            <button
              type="submit"
              class="btn"
              [class.btn-danger]="c.live"
              [class.btn-primary]="!c.live"
              [disabled]="busy()"
            >
              {{ 'Change order' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    .line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .failure {
      overflow-wrap: anywhere;
    }
  `,
})
export class OrderChangeSheet {
  private readonly api = inject(ManualOrdersService);
  private readonly largeOrders = inject(LargeOrderService);

  protected readonly current = signal<Open | null>(null);
  protected readonly quantity = signal('');
  protected readonly limit = signal('');
  protected readonly reason = signal('');
  protected readonly allowReduce = signal(false);
  protected readonly refusal = signal<OrderRefusal | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly tried = signal(false);

  protected readonly reasonOk = computed(() => reasonLongEnough(this.reason()));
  protected readonly problem = computed(() => {
    const c = this.current();
    if (!(Number(this.quantity()) > 0)) return msg('Enter a quantity above zero.');
    if (c?.order.asked_order_type === 'limit' && !(Number(this.limit()) > 0)) {
      return msg('Enter a limit price above zero.');
    }
    if (!this.reasonOk()) return msg('Say why in a few words (3 letters or more).');
    return null;
  });
  protected readonly valid = computed(() => this.problem() === null);
  protected readonly num = formatQuantity;
  protected readonly reasonMax = REASON_MAX;

  open(order: OrderView, live: boolean): Promise<ManualOrderResult | null> {
    this.current()?.resolve(null);
    this.quantity.set(String(order.quantity));
    this.limit.set(order.asked_limit_price == null ? '' : String(order.asked_limit_price));
    this.reason.set('');
    this.allowReduce.set(false);
    this.refusal.set(null);
    this.failure.set(null);
    this.tried.set(false);
    return new Promise((resolve) => this.current.set({ order, live, resolve }));
  }

  /** Keep the order. Ignored while a change is on its way: the server may already have made it. */
  protected close(result: ManualOrderResult | null): void {
    if (this.busy()) return;
    const c = this.current();
    this.current.set(null);
    c?.resolve(result);
  }

  protected async submit(): Promise<void> {
    const c = this.current();
    if (!c) return;
    this.tried.set(true);
    if (!this.valid()) return;
    this.busy.set(true);
    this.failure.set(null);
    try {
      const body = {
        quantity: Number(this.quantity()),
        limit_price: c.order.asked_order_type === 'limit' ? Number(this.limit()) : null,
        reason: this.reason().trim(),
        allow_reduce: this.allowReduce(),
      };
      // A large new order is asked about before the working one is cancelled,
      // so stopping there keeps the order and everything typed here.
      const result = await this.largeOrders.send((confirmAmount) =>
        this.api.change(
          c.order.client_id,
          confirmAmount === null ? body : { ...body, confirm_amount: confirmAmount },
        ),
      );
      if (!result) return;
      // Resolve the order this change was for, even if the sheet moved on.
      if (this.current() === c) this.current.set(null);
      c.resolve(result);
    } catch (err) {
      const refused = refusalOf(err);
      this.refusal.set(refused);
      if (!refused) {
        this.failure.set(
          err instanceof ApiError && err.code === 'step_up_required'
            ? msg('Not changed. A real-money order needs a fresh code from your app.')
            : errorMessage(err),
        );
      }
    } finally {
      this.busy.set(false);
    }
  }
}
