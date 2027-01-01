import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  type OnInit,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AlertTriggersService } from '../../api/alert-triggers.service';
import { ManualOrdersService } from '../../api/manual-orders.service';
import type { ManualOrderRequest, ManualOrderResult, TradePlanView } from '../../api/models';
import { PortfolioService } from '../../api/portfolio.service';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService, type TicketLine } from '../../core/confirm/confirm.service';
import { LargeOrderService } from '../../core/confirm/large-order.service';
import {
  formatDate,
  formatMoney,
  formatNumber,
  formatPrice,
  formatQuantity,
  roundPrice,
} from '../../core/format/format';
import { LivePricesService } from '../../core/live/live-prices.service';
import { LivePrice } from '../../shared/ui/live-price';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { haltBlockedText } from '../../core/halts/halt-view';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { brokerClause } from '../../shared/broker-words';
import { AlertPrices } from '../../shared/ui/alert-prices';
import { BusyButton } from '../../shared/ui/busy-button';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { ErrorState } from '../../shared/ui/states';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { priceLimitWords } from '../../shared/order-type';
import { SideTag } from '../../shared/ui/side-tag';
import { EarningsWarningLine } from './earnings-warning';
import {
  OrderRefusalPanel,
  type OrderRefusal,
  refusalOf,
  ruleLabel,
  tidyMessage,
} from './order-refusal';
import { OrderStatus } from './order-status';
import { TaxPreviewPanel, type TaxQuestion } from './tax-preview';
import { costsLine } from '../../shared/ui/order-costs';
import { bookLines, brokerCostLines, brokerQuoteLine } from './broker-preview';
import { type HasUnsavedChanges, warnBeforeUnload } from '../../core/router/unsaved-changes';

type Side = 'buy' | 'sell';
type OrderType = 'market' | 'limit' | 'stop' | 'stop_limit';
type Tif = 'day' | 'gtc';
type RiskMode = 'percent' | 'amount';
type TicketField =
  | 'side'
  | 'ticker'
  | 'quantity'
  | 'limit'
  | 'reason'
  | 'stop'
  | 'target'
  | 'risk'
  | 'trigger'
  | 'type';
type TicketErrors = Partial<Record<TicketField, string>>;

/** The request's field names as the server names them, to the ticket's fields. */
const SERVER_FIELDS: Readonly<Record<string, TicketField>> = {
  ticker: 'ticker',
  quantity: 'quantity',
  limit_price: 'limit',
  reason: 'reason',
  stop_price: 'stop',
  target_price: 'target',
  trigger_price: 'trigger',
  order_type: 'type',
  time_in_force: 'type',
};

/**
 * A server answer that one ticket field is to blame for (REQ-EXEC-MAN-15):
 * a refusal that names its field (a ticker with no recent price, a
 * fraction at a whole-share broker) or a 422 on a field. Null otherwise.
 */
export function serverFieldErrors(err: unknown): TicketErrors | null {
  if (!(err instanceof ApiError)) return null;
  const out: TicketErrors = {};
  const named = err.problem['field'];
  if (err.code === 'order_refused' && typeof named === 'string' && SERVER_FIELDS[named]) {
    out[SERVER_FIELDS[named]] = tidyMessage(err.message);
  }
  if (err.status === 422) {
    for (const f of err.fieldErrors) {
      const field = SERVER_FIELDS[f.field];
      if (field && !out[field]) out[field] = tidyMessage(f.message);
    }
  }
  return Object.keys(out).length ? out : null;
}

/** Crypto trades in fractions at every broker (EODHD crypto ids end in .CC). */
function tradesInFractions(ticker: string): boolean {
  return ticker.trim().toUpperCase().endsWith('.CC');
}

const SIDES: SegmentOption<Side>[] = [
  { value: 'buy', label: msg('Buy') },
  { value: 'sell', label: msg('Sell') },
];
const TYPES: SegmentOption<OrderType>[] = [
  { value: 'market', label: msg('Market') },
  { value: 'limit', label: msg('Limit') },
];
/** A book at a broker also takes stop orders (REQ-EXEC-MAN-13). */
const BROKER_TYPES: SegmentOption<OrderType>[] = [
  ...TYPES,
  { value: 'stop', label: msg('Stop') },
  { value: 'stop_limit', label: msg('Stop limit') },
];
const TIFS: SegmentOption<Tif>[] = [
  { value: 'day', label: msg('Today only') },
  { value: 'gtc', label: msg('Until cancelled') },
];

/** The order type takes a limit price. */
export function usesLimit(type: string): boolean {
  return type === 'limit' || type === 'stop_limit';
}

/** The order type waits for a trigger price. */
export function isStop(type: string): boolean {
  return type === 'stop' || type === 'stop_limit';
}

/** "Limit at 95.00", "Stop at 110.00" or "Stop at 110.00, limit 111.00". */
export function typeText(r: ManualOrderResult): string {
  const money = (v: number | null | undefined) => formatPrice(v ?? 0, r.currency);
  if (r.order_type === 'stop_limit') {
    return t('Stop at {trigger}, limit {price}', {
      trigger: money(r.trigger_price),
      price: money(r.limit_price),
    });
  }
  if (r.order_type === 'stop') return t('Stop at {trigger}', { trigger: money(r.trigger_price) });
  if (r.order_type === 'limit') return t('Limit at {price}', { price: money(r.limit_price) });
  return r.live ? t('Market, at the next price') : t('Market, fills at the last close');
}

/**
 * Why a paper limit order would only be refused (REQ-EXEC-MAN-21), said
 * before anything is placed. Null when it fills, or when a broker decides.
 */
export function wontFillText(r: ManualOrderResult): string | null {
  if (r.fills_now !== false) return null;
  const close = formatPrice(r.reference_price, r.currency);
  const price = formatPrice(
    roundPrice(r.reference_price, r.currency, r.side === 'buy' ? 'up' : 'down'),
    r.currency,
  );
  return r.side === 'buy'
    ? t(
        'This would not fill. Your limit is below the last close, {close}, and a paper order fills at the last close or not at all. Set it to {price} or higher.',
        { close, price },
      )
    : t(
        'This would not fill. Your limit is above the last close, {close}, and a paper order fills at the last close or not at all. Set it to {price} or lower.',
        { close, price },
      );
}
const RISK_MODES: SegmentOption<RiskMode>[] = [
  { value: 'percent', label: msg('Percent of portfolio') },
  { value: 'amount', label: msg('Amount') },
];

/** An optional positive price field: null when empty, NaN when not a price. */
function optionalPrice(raw: string): number | null {
  if (!raw.trim()) return null;
  const n = Number(raw);
  return n > 0 ? n : Number.NaN;
}

/** "Risk 498.00 at the stop, 166 shares, 3.0 to 1" for a worked-out size. */
export function planText(p: TradePlanView): string {
  if (p.quantity === 0) {
    if (p.capped_by === 'cash') return t('Not enough cash for one share.');
    return p.note ? tidyMessage(p.note) : t('The risk is too small for one share.');
  }
  const parts = [
    t('{quantity} shares risk {risk} at the stop', {
      quantity: formatQuantity(p.quantity),
      risk: formatMoney(p.risk_amount, { currency: p.currency }),
    }),
  ];
  if (p.reward_risk !== null && p.reward_risk !== undefined) {
    parts.push(
      t('{ratio} to 1 reward to risk', { ratio: formatNumber(p.reward_risk, { digits: 1 }) }),
    );
  }
  if (p.capped_by === 'cash') parts.push(t('cut to the cash on hand'));
  return parts.join(', ') + '.';
}

/** A check slower than this says it is still running (REQ-EXEC-MAN-19). */
export const SLOW_CHECK_MS = { paper: 2_000, live: 5_000 };

/** A fresh idempotency key: the same key places an order once. */
function newKey(): string {
  const rand =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID().replace(/-/g, '').slice(0, 16)
      : Math.random().toString(36).slice(2, 18);
  return `console-${rand}`;
}

/** Ticket lines for a checked order: what would be placed, at what price. */
export function orderLines(r: ManualOrderResult, portfolio: string): TicketLine[] {
  // The prices and amounts are the instrument's, not the portfolio's.
  const { currency } = r;
  const lines: TicketLine[] = [
    { label: t('Portfolio'), value: portfolio },
    { label: t('Ticker'), value: r.ticker },
    { label: t('Quantity'), value: formatQuantity(r.quantity) },
  ];
  if (r.quantity !== r.requested_quantity) {
    lines.push({ label: t('Asked for'), value: formatQuantity(r.requested_quantity) });
  }
  lines.push({ label: t('Type'), value: typeText(r) });
  const worst = priceLimitWords(r);
  if (worst && r.fills_now === null) lines.push({ label: t('Price limit'), value: worst });
  if (r.time_in_force) {
    lines.push({
      label: t('Works'),
      value: r.time_in_force === 'gtc' ? t('Until cancelled') : t('Today only'),
    });
  }
  lines.push({ label: t('Last close'), value: formatPrice(r.reference_price, currency) });
  lines.push(...brokerQuoteLine(r));
  if (r.stop_price !== null && r.stop_price !== undefined) {
    // At a broker that holds no stop the price is only a plan (REQ-EXEC-DOWN-10).
    const label = r.stop_note ? t('Stop, plan only') : t('Stop');
    lines.push({ label, value: formatPrice(r.stop_price, currency) });
  }
  if (r.target_price !== null && r.target_price !== undefined) {
    lines.push({ label: t('Target'), value: formatPrice(r.target_price, currency) });
  }
  if (r.reward_risk !== null && r.reward_risk !== undefined) {
    lines.push({
      label: t('Reward to risk'),
      value: t('{ratio} to 1', { ratio: formatNumber(r.reward_risk, { digits: 1 }) }),
    });
  }
  lines.push({
    label: t('About'),
    value: formatMoney(r.quantity * (r.limit_price ?? r.trigger_price ?? r.reference_price), {
      currency,
    }),
  });
  // Every ticket, paper included, says what the order should cost (REQ-UX-MONEY-8).
  lines.push(costsLine(r.estimated_costs?.total ?? null, currency, r.estimated_costs?.taxes));
  return [...lines, ...bookLines(r), ...brokerCostLines(r)];
}

/**
 * Place an order by hand on the picked portfolio. The trader fills the
 * ticket and reviews it: every halt and risk rule runs, nothing is placed,
 * and the checked order opens as a ticket to place or cancel. A real-money book asks for a fresh code first and the ticker
 * typed on the ticket. A refused order shows each rule's adjustment, and
 * when the rules allow a smaller order the trader may accept it.
 *
 * `?ticker=&side=` prefill the ticket (from a chart or a holding). With
 * `?alert=` it comes from a notification: the alert's price and time show
 * next to the last close and its day, and side and quantity start empty.
 */
@Component({
  selector: 'app-manual-ticket-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(window:beforeunload)': 'onBeforeUnload($event)' },
  imports: [
    AlertPrices,
    BusyButton,
    ErrorState,
    NoBook,
    TranslatePipe,
    RouterLink,
    Segmented,
    SideTag,
    ModeStamp,
    PermissionNote,
    OrderRefusalPanel,
    OrderStatus,
    EarningsWarningLine,
    TaxPreviewPanel,
    TickerInput,
    LivePrice,
  ],
  template: `
    <div class="layout">
      <!-- No list, no name of the book this trades in: say so, and read it again. -->
      @if (book() === 'failed') {
        <app-no-book state="failed" />
      }
      <!-- The ticket: a side sheet on the right (a bottom sheet on phones). -->
      <section
        class="ticket-sheet"
        [class.live]="live()"
        [attr.data-side]="sideField()"
        [attr.aria-labelledby]="modeKnown() ? 'ticket-mode ticket-form-title' : 'ticket-form-title'"
      >
        <header class="sheet-head">
          <!-- The region's name starts with the mode in words: "LIVE, real money Order ticket" (EXEC-MAN-18). -->
          <!-- Out of sight, in its own room, until it is known: never PAPER on a real-money book. -->
          <app-mode-stamp
            id="ticket-mode"
            [live]="live()"
            [style.visibility]="modeKnown() ? null : 'hidden'"
          />
          <h2 id="ticket-form-title">{{ 'Order ticket' | t }}</h2>
          <span class="book">{{ portfolioName() }}</span>
        </header>
        <form class="form" novalidate (submit)="$event.preventDefault(); place()">
          <p class="lead">
            {{ 'Trades in' | t }} <strong>{{ portfolioName() }}</strong>{{
              ". It goes through the same halts and risk limits as a strategy's order." | t
            }}
            @if (live()) {
              {{ 'This portfolio trades real money.' | t }}
            }
          </p>

          @if (alert()) {
            @if (fromAlert.hasValue()) {
              @let a = fromAlert.value();
              <section class="from-alert" aria-labelledby="mo-alert-title">
                <h3 id="mo-alert-title">
                  {{ 'From your alert: {title}' | t: { title: a.title } }}
                </h3>
                <app-alert-prices [trigger]="a" />
              </section>
            } @else if (fromAlert.error(); as err) {
              <app-error-state
                item
                [title]="'Could not load your alert' | t"
                [error]="err"
                (retry)="fromAlert.reload()"
              />
            }
          }

          <div class="field side-field">
            <span class="label">{{ 'Side' | t }}</span>
            <app-segmented
              class="side-seg"
              [label]="'Side' | t"
              emphasis="strong"
              [options]="sides"
              [value]="$any(sideField())"
              (valueChange)="edit(sideField, $any($event))"
            />
            <span class="side-now" aria-live="polite">
              @if (sideField(); as side) {
                <app-side-tag [side]="side" />
                {{ side === 'buy' ? ('You are buying' | t) : ('You are selling' | t) }}
              } @else if (errors().side; as e) {
                <span class="hint error" data-error="side">{{ e }}</span>
              } @else {
                {{ 'Pick buy or sell. Your alert does not choose for you.' | t }}
              }
            </span>
          </div>

          <div class="pair">
            <app-ticker-input
              [label]="'Ticker' | t"
              idPrefix="mo-ticker"
              [placeholder]="'e.g. AAPL' | t"
              [single]="true"
              [tickers]="tickerField() ? [tickerField()] : []"
              [error]="errors().ticker ?? null"
              (tickersChange)="edit(tickerField, $event[0] ?? '')"
            />
            <div class="field">
              <label for="mo-qty">{{ 'Quantity' | t }}</label>
              <input
                id="mo-qty"
                class="input num"
                type="number"
                inputmode="decimal"
                min="0"
                step="any"
                [value]="quantity()"
                [attr.aria-invalid]="!!errors().quantity"
                [attr.aria-describedby]="errors().quantity ? 'mo-qty-error' : null"
                (input)="edit(quantity, $any($event.target).value)"
              />
              @if (errors().quantity; as e) {
                <span id="mo-qty-error" class="hint error">{{ e }}</span>
              }
            </div>
          </div>
          @if (latest(); as p) {
            <p class="now">
              <app-live-price [ticker]="tickerField()" [withChange]="true" />
              @if (p.state !== 'close' && p.close !== null) {
                <!-- A paper order fills at this one, so it stays in sight. -->
                <span class="last-close">{{
                  'Last close {price} on {day}'
                    | t: { price: price(p.close, p.currency), day: day(p.closeOn) }
                }}</span>
              }
            </p>
          }
          <app-earnings-warning [ticker]="tickerField()" />

          <div class="field">
            <span class="label">{{ 'Order type' | t }}</span>
            <app-segmented
              [label]="'Order type' | t"
              [options]="types()"
              [value]="orderType()"
              [problemId]="errors().type ? 'mo-type-error' : null"
              (valueChange)="edit(orderType, $any($event))"
            />
            @if (errors().type; as e) {
              <span id="mo-type-error" class="hint error" role="alert">{{ e }}</span>
            }
          </div>

          @if (stopType()) {
            <div class="pair">
              <div class="field">
                <label for="mo-trigger">{{ 'Trigger price' | t }}</label>
                <input
                  id="mo-trigger"
                  class="input num"
                  type="number"
                  inputmode="decimal"
                  min="0"
                  step="any"
                  [value]="trigger()"
                  [attr.aria-invalid]="!!errors().trigger"
                  [attr.aria-describedby]="
                    errors().trigger ? 'mo-trigger-error' : 'mo-trigger-hint'
                  "
                  (input)="edit(trigger, $any($event.target).value)"
                />
                @if (errors().trigger; as e) {
                  <span id="mo-trigger-error" class="hint error">{{ e }}</span>
                } @else {
                  <span id="mo-trigger-hint" class="hint">
                    {{
                      'The order waits at your broker until the price reaches this. A buy triggers above the last close, a sale below it.'
                        | t
                    }}
                  </span>
                }
              </div>
              <div class="field">
                <span class="label">{{ 'Works' | t }}</span>
                <app-segmented
                  [label]="'Works' | t"
                  [options]="tifs"
                  [value]="tif()"
                  (valueChange)="edit(tif, $any($event))"
                />
              </div>
            </div>
          }

          @if (limitType()) {
            <div class="field">
              <label for="mo-limit">{{ 'Limit price' | t }}</label>
              <input
                id="mo-limit"
                class="input num"
                type="number"
                inputmode="decimal"
                min="0"
                step="any"
                [value]="limit()"
                [attr.aria-invalid]="!!errors().limit"
                [attr.aria-describedby]="errors().limit ? 'mo-limit-error' : 'mo-limit-hint'"
                (input)="edit(limit, $any($event.target).value)"
              />
              @if (errors().limit; as e) {
                <span id="mo-limit-error" class="hint error">{{ e }}</span>
              } @else if (stopType()) {
                <span id="mo-limit-hint" class="hint">
                  {{
                    'Once triggered, the order fills at this price or better, or not at all.' | t
                  }}
                </span>
              } @else {
                <span id="mo-limit-hint" class="hint">
                  {{
                    'A paper order fills at the last close or not at all. It does not wait for your price.'
                      | t
                  }}
                </span>
              }
            </div>
          }

          <fieldset class="plan">
            <legend>
              {{ 'Trade plan' | t }} <span class="optional">{{ 'Optional' | t }}</span>
            </legend>
            <div class="pair">
              <div class="field">
                <label for="mo-stop">{{ 'Stop' | t }}</label>
                <input
                  id="mo-stop"
                  class="input num"
                  type="number"
                  inputmode="decimal"
                  min="0"
                  step="any"
                  [value]="stop()"
                  [attr.aria-invalid]="!!errors().stop"
                  [attr.aria-describedby]="errors().stop ? 'mo-stop-error' : 'mo-stop-hint'"
                  (input)="edit(stop, $any($event.target).value)"
                />
              </div>
              <div class="field">
                <label for="mo-target">{{ 'Target' | t }}</label>
                <input
                  id="mo-target"
                  class="input num"
                  type="number"
                  inputmode="decimal"
                  min="0"
                  step="any"
                  [value]="target()"
                  [attr.aria-invalid]="!!errors().target"
                  [attr.aria-describedby]="errors().target ? 'mo-target-error' : null"
                  (input)="edit(target, $any($event.target).value)"
                />
              </div>
            </div>
            @if (errors().stop; as e) {
              <span id="mo-stop-error" class="hint error">{{ e }}</span>
            } @else {
              <span id="mo-stop-hint" class="hint">
                @if (stopNote(); as why) {
                  {{
                    '{why}. The stop sets the size and goes in your journal. Nothing sells at it.'
                      | t: { why: why | t }
                  }}
                } @else if (live()) {
                  {{ 'Your broker gets a stop order once the entry fills.' | t }}
                } @else {
                  {{
                    'Paper does not sell at your stop. It sets the size and goes in your journal.'
                      | t
                  }}
                }
              </span>
            }
            @if (errors().target; as e) {
              <span id="mo-target-error" class="hint error">{{ e }}</span>
            }
            <div class="field">
              <span class="label">{{ 'Size from risk' | t }}</span>
              <app-segmented
                [label]="'Risk as' | t"
                [options]="riskModes"
                [value]="riskMode()"
                (valueChange)="riskMode.set($any($event)); plan.set(null)"
              />
            </div>
            <div class="risk-row">
              <label for="mo-risk" class="visually-hidden">
                {{
                  riskMode() === 'percent'
                    ? ('Risk, percent of the portfolio' | t)
                    : ('Risk, amount' | t)
                }}
              </label>
              <input
                id="mo-risk"
                class="input num"
                type="number"
                inputmode="decimal"
                min="0"
                step="any"
                [placeholder]="riskMode() === 'percent' ? '1' : '500'"
                [value]="risk()"
                [attr.aria-invalid]="!!errors().risk"
                [attr.aria-describedby]="errors().risk ? 'mo-risk-error' : 'mo-plan-result'"
                (input)="risk.set($any($event.target).value); plan.set(null)"
              />
              @if (riskMode() === 'percent') {
                <span class="unit" aria-hidden="true">%</span>
              }
              <button type="button" class="btn" [appBusy]="busy()" (click)="workOutSize()">
                {{ 'Work out size' | t }}
              </button>
            </div>
            @if (errors().risk; as e) {
              <span id="mo-risk-error" class="hint error">{{ e }}</span>
            }
            <p id="mo-plan-result" class="hint" aria-live="polite">
              @if (plan(); as pl) {
                {{ planLine(pl) }}
              } @else {
                {{ 'The size whose loss at the stop fits your risk, in whole shares.' | t }}
              }
            </p>
          </fieldset>

          <div class="field">
            <label for="mo-reason"
              >{{ 'Why this trade' | t }} <span class="muted">{{ '(needed)' | t }}</span></label
            >
            <textarea
              id="mo-reason"
              aria-required="true"
              class="input"
              rows="2"
              maxlength="500"
              [value]="reason()"
              [attr.aria-invalid]="!!errors().reason"
              [attr.aria-describedby]="errors().reason ? 'mo-reason-error' : 'mo-reason-hint'"
              (input)="reason.set($any($event.target).value)"
            ></textarea>
            @if (errors().reason; as e) {
              <span id="mo-reason-error" class="hint error">{{ e }}</span>
            } @else {
              <span id="mo-reason-hint" class="hint">{{
                'A few words, 3 letters or more. Kept with the order and in your journal.' | t
              }}</span>
            }
          </div>

          <!-- What the ticket says so far, in mono rows. -->
          <dl class="preview" [attr.aria-label]="'Your order so far' | t">
            <div>
              <dt>{{ 'Order' | t }}</dt>
              @if (tickerField() && previewQty() !== '0') {
                <dd>
                  @if (sideField(); as side) {
                    <app-side-tag [side]="side" />
                  }
                  <span class="num">{{ previewQty() }}</span>
                  <strong>{{ tickerField() }}</strong>
                </dd>
              } @else {
                <dd class="muted">{{ 'Add a ticker and a quantity' | t }}</dd>
              }
            </div>
            <div>
              <dt>{{ 'Price' | t }}</dt>
              <dd [class.num]="orderType() !== 'market'">{{ previewPrice() }}</dd>
            </div>
            @if (previewValue(); as v) {
              <div>
                <dt>{{ 'About' | t }}</dt>
                <dd class="num">{{ v }}</dd>
              </div>
            }
          </dl>

          <div class="actions">
            <button
              type="submit"
              class="btn confirm"
              [class.btn-live]="live()"
              [class.btn-primary]="!live()"
              [disabled]="!canTrade() || !!stopped()"
              [appBusy]="busy() || placing()"
              [attr.aria-describedby]="stopped() ? 'ticket-stopped' : null"
            >
              {{ 'Review order' | t }}
            </button>
            @if (stopped(); as why) {
              <p id="ticket-stopped" class="stopped">{{ why }}</p>
            }
            <p class="checking" role="status">
              @if (slow()) {
                {{
                  live()
                    ? ('Still waiting for the broker. Nothing has been sent.' | t)
                    : ('Still checking the order. Nothing has been placed.' | t)
                }}
              }
            </p>
            <app-permission-note permission="portfolio.trade" />
          </div>
        </form>

        <aside class="result-area" [attr.aria-label]="'Order result' | t">
          <app-tax-preview [question]="taxQuestion()" />

          @if (refusal(); as r) {
            <app-order-refusal
              [refusal]="r"
              [allowReduce]="allowReduce()"
              (allowReduceChange)="setAllowReduce($event)"
            />
            @if (canOverride() && r.adjustments.length) {
              <button type="button" class="btn" [appBusy]="busy()" (click)="overrideOnce()">
                {{ 'Let it through once' | t }}
              </button>
            }
          }
          @if (failure(); as f) {
            <p class="failure callout" data-tone="loss" role="alert">{{ f }}</p>
          }
          @if (wontFill()) {
            <div class="result callout" data-tone="warn" role="alert">
              <p>
                {{
                  'Nothing was placed. This limit would not fill, so the order would be refused.'
                    | t
                }}
              </p>
              <a class="text-link" routerLink="/notifications/price-alerts">{{
                'Get an alert when the price gets there' | t
              }}</a>
            </div>
          }

          @if (placed(); as r) {
            <div class="result callout" role="status">
              <p class="result-head">
                <app-side-tag [side]="r.side" />
                <span class="num">{{ num(r.quantity) }} {{ r.ticker }}</span>
                <app-order-status [status]="r.status" [reason]="r.reason ?? null" />
              </p>
              @if (
                r.status === 'partially_filled' &&
                r.fill_price !== null &&
                r.fill_price !== undefined
              ) {
                <p class="num-text">
                  {{
                    'Filled {filled} of {quantity} at {price} on average. {rest} still working.'
                      | t
                        : {
                            filled: num(r.filled_quantity ?? 0),
                            quantity: num(r.quantity),
                            price: price(r.fill_price, r.currency),
                            rest: num(r.quantity - (r.filled_quantity ?? 0)),
                          }
                  }}
                </p>
              } @else if (r.fill_price !== null && r.fill_price !== undefined) {
                <p class="num-text">
                  {{ 'Filled at {price}' | t: { price: price(r.fill_price, r.currency) } }}
                </p>
              }
              @if (r.protective_stop) {
                <p>
                  {{
                    'Your stop at {price} is working at the broker.'
                      | t: { price: price(r.stop_price ?? 0, r.currency) }
                  }}
                </p>
              } @else if (r.stop_note) {
                <p data-testid="stop-not-held">
                  {{ '{why}. Nothing sells at your stop.' | t: { why: r.stop_note | t } }}
                </p>
              } @else if (r.stop_price && live()) {
                <p>{{ 'The stop goes to your broker once the entry fills.' | t }}</p>
              }
              <a class="text-link" [routerLink]="['/orders', r.client_id]">{{
                'Open the order' | t
              }}</a>
            </div>
          }
        </aside>
      </section>

      <p class="history">
        {{
          'Orders you place by hand stay on Orders, where a working one can be changed or cancelled.'
            | t
        }}
        <a class="text-link" routerLink="/orders" [queryParams]="{ origin: 'manual' }">{{
          'See your orders by hand' | t
        }}</a>
      </p>
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    /* One ticket, then the way to the orders placed by hand (F16).
       Phones: the ticket as a bottom sheet. */
    .layout {
      display: grid;
      gap: var(--space-6);
      grid-template-columns: minmax(0, 1fr);
      max-width: 40rem;
    }
    .history {
      min-width: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .ticket-sheet {
      display: grid;
      gap: var(--space-5);
      min-width: 0;
      padding: var(--space-5);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
    }
    /* Real money: a brass edge on the ticket. */
    .ticket-sheet.live {
      border-color: var(--brass-fill);
      box-shadow: inset 0 0 0 1px var(--brass-fill);
    }
    @include bp.phone {
      .ticket-sheet {
        margin-inline: calc(-1 * var(--gutter));
        padding: var(--space-5) var(--gutter);
        border-width: 1px 0 0;
        border-radius: var(--r-sheet) var(--r-sheet) 0 0;
      }
    }
    .sheet-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      padding-bottom: var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    .sheet-head h2 {
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
    }
    .book {
      margin-left: auto;
      color: var(--muted);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .form {
      display: grid;
      gap: var(--space-5);
      min-width: 0;
    }
    .lead {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .from-alert {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      padding: var(--space-3) var(--space-4);
      border-radius: var(--r-ctl);
      background: var(--sunk);
      overflow-wrap: anywhere;
    }
    .from-alert h3 {
      margin: 0;
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    /* The latest price of the picked ticker, read before the size is typed. */
    .now {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-4);
      margin: calc(-1 * var(--space-2)) 0 0;
      font-size: var(--text-md);
    }
    .last-close {
      color: var(--muted);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
    }
    .label {
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
    .pair {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--space-3);
      align-items: start;
    }
    /* Buy or Sell fills the whole width; the picked side takes the side tag's
       soft green or red with a 1px edge. The solid fill is for the confirm step. */
    .side-seg {
      display: block;
    }
    .side-seg ::ng-deep .segment {
      /* The field height: 40px, 44px on phones and touch screens. */
      min-height: var(--input-h);
      font-size: var(--text-body);

      @include bp.coarse {
        min-height: var(--touch-min);
      }
      font-weight: var(--weight-semibold);
    }
    /* Doubled classes win over the segmented's strong emphasis. */
    .side-seg ::ng-deep .segmented .segment.segment:nth-child(1)[aria-checked='true'] {
      border-color: var(--up);
      background: var(--up-soft);
      color: var(--up);
    }
    .side-seg ::ng-deep .segmented .segment.segment:nth-child(2)[aria-checked='true'] {
      border-color: var(--down);
      background: var(--down-soft);
      color: var(--down);
    }
    app-earnings-warning:not(:has(*)) {
      display: none;
    }
    .side-now {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 20px;
      color: var(--ink-2);
      font-size: var(--text-sm);
      line-height: 20px;
    }
    /* The plan: a hairline and a title, no box inside the sheet. */
    .plan {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
      margin: 0;
      padding: var(--space-4) 0 0;
      border: 0;
      border-top: 1px solid var(--rule);
    }
    .plan legend {
      float: left;
      width: 100%;
      padding: 0;
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .plan .optional {
      margin-left: var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
    }
    .risk-row {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .risk-row .input {
      flex: 1 1 8rem;
      min-width: 0;
    }
    /* The unit beside the field, so the placeholder never reads as a value (F131). */
    .unit {
      align-self: center;
      margin-left: calc(-1 * var(--space-1));
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-md);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    /* What the ticket says so far: mono rows on a sunk well. */
    .stopped {
      flex-basis: 100%;
      color: var(--warn);
      font-size: var(--text-sm);
    }
    .checking {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-md);
    }
    .checking:empty {
      display: none;
    }
    .preview {
      display: grid;
      margin: 0;
      padding: var(--space-2) var(--space-4);
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    .preview > div {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      min-height: 36px;
      border-bottom: 1px solid var(--rule);
    }
    .preview > div:last-child {
      border-bottom: 0;
    }
    .preview dt {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .preview dd {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
      margin: 0;
      font-size: var(--text-md);
      text-align: right;
      overflow-wrap: anywhere;
    }
    .actions {
      display: grid;
      gap: var(--space-2);
    }
    .confirm {
      width: 100%;
      min-height: var(--touch-min);
      font-size: var(--text-body);
    }
    .result-area {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .result-area:empty {
      display: none;
    }
    .failure {
      overflow-wrap: anywhere;
    }
    .result {
      display: grid;
      justify-items: start;
      gap: var(--space-2);
    }
    .result-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class ManualTicketPage implements OnInit, HasUnsavedChanges {
  private readonly api = inject(ManualOrdersService);
  private readonly alerts = inject(AlertTriggersService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly stepUp = inject(StepUpService);
  private readonly confirm = inject(ConfirmService);
  private readonly largeOrders = inject(LargeOrderService);
  private readonly toasts = inject(ToastService);

  /** Query params that prefill the ticket. */
  readonly ticker = input<string>();
  readonly side = input<string>();
  /** `price.12`: the alert this ticket was opened from. */
  readonly alert = input<string>();

  protected readonly fromAlert = resource({
    params: () => (this.alert() ? { ref: this.alert()!, ticker: this.ticker() } : undefined),
    loader: ({ params }) => this.alerts.get(params.ref, params.ticker),
  });

  protected readonly book = computed(() => bookState(this.ctx, { needsList: true }));
  protected readonly sides = SIDES;
  protected readonly tifs = TIFS;
  protected readonly riskModes = RISK_MODES;

  protected readonly tickerField = signal('');
  /** Empty on a ticket an alert opened: the trader picks it (REQ-UX-XAREA-5). */
  protected readonly sideField = signal<Side | null>('buy');
  protected readonly quantity = signal('');
  protected readonly orderType = signal<OrderType>('market');
  protected readonly limit = signal('');
  protected readonly trigger = signal('');
  protected readonly tif = signal<Tif>('day');
  /** Your one-time override for the order as it stands (REQ-PORT-PRE-11). */
  private readonly overrideId = signal<string | null>(null);
  protected readonly reason = signal('');
  protected readonly allowReduce = signal(false);
  protected readonly stop = signal('');
  protected readonly target = signal('');
  protected readonly riskMode = signal<RiskMode>('percent');
  protected readonly risk = signal('');
  protected readonly plan = signal<TradePlanView | null>(null);
  /** The ticker's last close, once a size or a check has read it. */
  private readonly lastClose = signal<{
    ticker: string;
    price: number;
    currency: string | null | undefined;
  } | null>(null);
  private readonly triedPlan = signal(false);

  protected readonly busy = signal(false);
  /** Review order is under way, from the first tap to the answer. */
  protected readonly placing = signal(false);
  protected readonly tried = signal(false);
  protected readonly preview = signal<ManualOrderResult | null>(null);
  /** The check is past its normal time: say it is still running. */
  protected readonly slow = signal(false);
  protected readonly refusal = signal<OrderRefusal | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly placed = signal<ManualOrderResult | null>(null);
  /** The check said this paper limit order would not fill, so nothing was placed. */
  protected readonly wontFill = signal(false);
  private key = newKey();

  /** Real money: the list says so, or the server's check of this order did. */
  protected readonly live = computed(() => this.ctx.live() || !!this.preview()?.live);
  /** Paper or real money is known: the portfolio list is read, or the check said real money. */
  protected readonly modeKnown = computed(() => this.live() || this.book() === 'ready');
  protected readonly portfolioName = computed(
    () => this.ctx.current()?.name ?? t('your portfolio'),
  );
  private readonly currency = computed(() => this.ctx.current()?.base_currency ?? null);
  protected readonly canTrade = computed(() => this.session.can('portfolio.trade'));
  private readonly halts = inject(HaltStateService);
  private readonly portfolioApi = inject(PortfolioService);
  /** The halt that holds this order's side in the picked portfolio. */
  private readonly halt = computed(() => {
    const id = this.ctx.current()?.id;
    // No side picked yet (from an alert): only a stop on all orders holds it.
    return id ? this.halts.holding()(id, this.sideField() ?? 'sell') : null;
  });
  /** A halt on buys still lets a buy close a short, so look whether there is one. */
  private readonly holdings = resource({
    params: () =>
      this.halt()?.halt === 'buys' ? { portfolio: this.ctx.current()?.id } : undefined,
    loader: () => this.portfolioApi.get(),
  });
  /** Why Review order is off: "Trading is stopped for Main book." (REQ-UX-STATE-4). */
  protected readonly stopped = computed(() => {
    const halt = this.halt();
    if (!halt) return null;
    if (halt.halt === 'buys') {
      // Not known yet, or not readable: the server's own check decides.
      if (!this.holdings.hasValue()) return null;
      const typed = this.tickerField().trim().toUpperCase();
      const shorts = this.holdings
        .value()
        .positions.filter((p) => p.quantity < 0)
        .flatMap((p) => [p.ticker, p.ticker.split('.')[0]]);
      if (shorts.includes(typed)) return null;
    }
    return haltBlockedText(halt, this.portfolioName());
  });
  protected readonly canOverride = computed(() => this.session.can('risk.override'));
  /** Why this broker cannot hold a stop, as the server says it (eToro, REQ-EXEC-DOWN-10). */
  protected readonly stopNote = computed(
    () => this.preview()?.stop_note ?? this.ctx.current()?.stop_note ?? null,
  );
  /** Stop orders rest at a broker, so only a book whose broker holds them offers them. */
  protected readonly types = computed(() =>
    this.ctx.current()?.kind === 'broker' && !this.stopNote() ? BROKER_TYPES : TYPES,
  );
  protected readonly limitType = computed(() => usesLimit(this.orderType()));
  protected readonly stopType = computed(() => isStop(this.orderType()));

  /** What the server said about a field, until the ticket changes. */
  private readonly serverErrors = signal<TicketErrors>({});

  protected readonly errors = computed(() => {
    const out: TicketErrors = { ...this.serverErrors() };
    if (this.triedPlan()) this.planErrors(out);
    if ((this.tried() || this.triedPlan()) && !this.sideField()) out.side = t('Pick buy or sell.');
    if (!this.tried()) return out;
    if (!this.tickerField().trim()) out.ticker = t('Enter a ticker, like AAPL.US.');
    const qty = Number(this.quantity());
    if (!(qty > 0)) out.quantity = t('Enter a quantity above zero.');
    else if (this.wholeShares() && !Number.isInteger(qty)) {
      out.quantity = t('Enter a whole number. Your broker trades whole shares only.');
    }
    if (usesLimit(this.orderType()) && !(Number(this.limit()) > 0)) {
      out.limit = t('Enter a limit price above zero.');
    }
    if (isStop(this.orderType()) && !(Number(this.trigger()) > 0)) {
      out.trigger = t('Enter a trigger price above zero.');
    }
    if (this.reason().trim().length < 3) {
      out.reason = t('Say why in a few words (3 letters or more).');
    }
    this.planErrors(out);
    return out;
  });

  /** A book at a broker takes whole shares of anything but crypto. */
  private wholeShares(): boolean {
    return this.ctx.current()?.kind === 'broker' && !tradesInFractions(this.tickerField());
  }

  /** The tax preview's question: a real-money order once it has been checked. */
  protected readonly taxQuestion = computed<TaxQuestion | null>(() => {
    const p = this.preview();
    if (!p || !this.live()) return null;
    return {
      ticker: p.ticker,
      side: p.side,
      quantity: p.quantity,
      price: p.limit_price ?? p.reference_price,
    };
  });

  /**
   * Typed input not placed yet: a size, a price or the reason. A ticker or
   * side a link filled in is not typed input (REQ-UX-PAGE-12).
   */
  hasUnsavedChanges(): boolean {
    return [this.quantity, this.limit, this.trigger, this.reason, this.stop, this.target].some(
      (field) => field().trim() !== '',
    );
  }

  protected onBeforeUnload(event: BeforeUnloadEvent): void {
    warnBeforeUnload(event, this.hasUnsavedChanges());
  }

  constructor() {
    // The price shows once there is one, so the page asks for it, not the row.
    this.prices.watch(computed(() => [this.tickerField()]));
    // A check, a size or a refusal was for the portfolio picked then:
    // another one picked clears them, and the typed ticket stays (REQ-UX-SHELL-14).
    let before: string | null = null;
    effect(() => {
      const now = this.ctx.current()?.id ?? null;
      untracked(() => {
        if (before !== null && now !== before) {
          this.edit(this.plan, null);
          this.placed.set(null);
        }
      });
      before = now ?? before;
    });
  }

  ngOnInit(): void {
    const t = this.ticker();
    if (t) this.tickerField.set(t.toUpperCase());
    const s = this.side();
    if (s === 'buy' || s === 'sell') this.sideField.set(s);
    else if (this.alert()) this.sideField.set(null);
  }

  /** The ticket so far, for the preview rows. */
  protected readonly previewQty = computed(() => {
    const qty = Number(this.quantity());
    return qty > 0 ? formatQuantity(qty) : '0';
  });
  protected readonly previewPrice = computed(() => {
    if (isStop(this.orderType())) {
      const trigger = Number(this.trigger());
      return trigger > 0
        ? t('Stop at {trigger}', { trigger: this.typedPrice(trigger) })
        : t('Stop, no trigger yet');
    }
    if (this.orderType() === 'limit') {
      const limit = Number(this.limit());
      return limit > 0
        ? t('Limit {price}', { price: this.typedPrice(limit) })
        : t('Limit, no price yet');
    }
    if (this.live()) return t('Market, at the next price');
    const close = this.lastClose();
    return close && close.ticker === this.tickerField()
      ? t('Market. Fills at the last close, {price}', {
          price: formatPrice(close.price, close.currency),
        })
      : t('Market. Fills at the last close');
  });
  protected readonly previewValue = computed(() => {
    const qty = Number(this.quantity());
    const price = this.entryPrice();
    return qty > 0 && price !== null ? this.typedPrice(qty * price, false) : null;
  });

  protected readonly num = formatQuantity;
  protected planLine(p: TradePlanView): string {
    return planText(p);
  }

  private planErrors(out: TicketErrors): void {
    const stop = optionalPrice(this.stop());
    const target = optionalPrice(this.target());
    if (Number.isNaN(stop)) out.stop = t('Enter a stop price above zero, or leave it empty.');
    if (Number.isNaN(target)) out.target = t('Enter a target above zero, or leave it empty.');
    const price = this.entryPrice();
    if (stop !== null && !Number.isNaN(stop) && price !== null) {
      if (this.sideField() === 'buy' && stop >= price) {
        out.stop = t('For a buy, the stop goes below the price.');
      } else if (this.sideField() === 'sell' && stop <= price) {
        out.stop = t('For a sale, the stop goes above the price.');
      }
    }
    if (this.triedPlan()) {
      if (stop === null) out.stop = t('Enter the stop to size from risk.');
      if (!(Number(this.risk()) > 0)) out.risk = t('Enter the risk you accept, above zero.');
    }
  }

  /** The entry the stop is measured from: the limit, else the last close read. */
  private entryPrice(): number | null {
    if (usesLimit(this.orderType())) {
      const limit = Number(this.limit());
      return limit > 0 ? limit : null;
    }
    if (isStop(this.orderType())) {
      const trigger = Number(this.trigger());
      return trigger > 0 ? trigger : null;
    }
    const close = this.lastClose();
    return close && close.ticker === this.tickerField().trim().toUpperCase() ? close.price : null;
  }

  /** Size the entry from the chosen risk and the stop, then fill the quantity. */
  async workOutSize(): Promise<void> {
    this.triedPlan.set(true);
    const errs = this.errors();
    const ticker = this.tickerField().trim().toUpperCase();
    if (!ticker) {
      this.tried.set(true);
      this.triedPlan.set(false);
      return;
    }
    const side = this.sideField();
    if (errs.stop || errs.risk || !side) return;
    const body = { ...this.sizingBody(), side };
    this.busy.set(true);
    this.failure.set(null);
    try {
      const result = await this.api.plan(body);
      // The ticket changed while the size was on its way: this size is for
      // other inputs, so it must not fill the quantity.
      if (JSON.stringify({ ...body, ...this.sizingBody() }) !== JSON.stringify(body)) return;
      this.triedPlan.set(false);
      if (result.entry_is_close)
        this.lastClose.set({ ticker, price: result.entry_price, currency: result.currency });
      if (result.quantity > 0) this.edit(this.quantity, String(result.quantity));
      this.plan.set(result);
    } catch (err) {
      this.plan.set(null);
      this.failure.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
  /** The sizing request for the fields as they stand now. */
  private sizingBody() {
    const value = Number(this.risk());
    const limit = usesLimit(this.orderType()) ? Number(this.limit()) : NaN;
    return {
      ticker: this.tickerField().trim().toUpperCase(),
      side: this.sideField(),
      stop_price: Number(this.stop()),
      target_price: optionalPrice(this.target()),
      entry_price: limit > 0 ? limit : null,
      risk_percent: this.riskMode() === 'percent' ? value : null,
      risk_amount: this.riskMode() === 'amount' ? value : null,
    };
  }

  protected readonly price = formatPrice;
  protected readonly day = formatDate;
  private readonly prices = inject(LivePricesService);
  protected readonly latest = this.prices.of(this.tickerField);
  /** A price or amount typed here: in the instrument's currency once a check named it. */
  private typedPrice(v: number, price = true): string {
    const close = this.lastClose();
    const known = close?.ticker === this.tickerField().trim().toUpperCase() ? close.currency : null;
    return formatMoney(v, { currency: known, price });
  }

  /** Any change to the order makes the old check stale and needs a new key. */
  protected edit<T>(field: { set(v: T): void }, value: T): void {
    field.set(value);
    this.key = newKey();
    this.overrideId.set(null);
    this.serverErrors.set({});
    this.wontFill.set(false);
    this.preview.set(null);
    this.refusal.set(null);
    this.failure.set(null);
    this.allowReduce.set(false);
  }

  protected async setAllowReduce(on: boolean): Promise<void> {
    this.allowReduce.set(on);
    if (on) await this.place();
  }

  /** Run every check without placing anything. */
  private async check(): Promise<ManualOrderResult | null> {
    const body = this.request();
    if (!body) return null;
    this.busy.set(true);
    this.failure.set(null);
    this.placed.set(null);
    const slow = setTimeout(
      () => this.slow.set(true),
      this.live() ? SLOW_CHECK_MS.live : SLOW_CHECK_MS.paper,
    );
    try {
      const result = await this.api.preview(body);
      this.lastClose.set({
        ticker: result.ticker,
        price: result.reference_price,
        currency: result.currency,
      });
      this.preview.set(result);
      this.refusal.set(null);
      this.ctx.checkStamps([result]);
      return result;
    } catch (err) {
      this.showFailure(err);
      return null;
    } finally {
      clearTimeout(slow);
      this.slow.set(false);
      this.busy.set(false);
    }
  }

  /**
   * Review the order: check it, show it as a ticket to place or cancel (a
   * fresh code first for real money), then place it.
   */
  async place(): Promise<void> {
    // Off from the first tap until the answer: a double tap sends one order
    // (REQ-UX-MONEY-12).
    if (!this.request() || this.placing()) return;
    this.placing.set(true);
    try {
      await this.review();
    } finally {
      this.placing.set(false);
    }
  }

  private async review(): Promise<void> {
    let live = this.live();
    if (live) {
      const ok = await this.stepUp.ensure(
        t('Place a real-money order for {ticker}.', { ticker: this.tickerField() }),
      );
      if (!ok) return;
    }
    const checked = await this.check();
    if (!checked) return;
    const unmet = wontFillText(checked);
    if (unmet) {
      // Placing it could only be refused, so the ticket stays open on the limit.
      this.serverErrors.set({ limit: unmet });
      this.wontFill.set(true);
      this.host.nativeElement.querySelector<HTMLElement>('#mo-limit')?.focus();
      return;
    }
    // The server's check says whether the book trades real money; the picker
    // may not know (its list failed, or no default is picked).
    if (checked.live && !live) {
      const fresh = await this.stepUp.ensure(
        t('Place a real-money order for {ticker}.', { ticker: checked.ticker }),
      );
      if (!fresh) return;
      live = true;
    }
    const ok = await this.confirm.confirm({
      title:
        checked.side === 'buy'
          ? t('Buy {quantity} {ticker}?', {
              quantity: formatQuantity(checked.quantity),
              ticker: checked.ticker,
            })
          : t('Sell {quantity} {ticker}?', {
              quantity: formatQuantity(checked.quantity),
              ticker: checked.ticker,
            }),
      message: this.confirmText(checked, live),
      confirmLabel: t('Place order'),
      tone: live ? 'danger' : 'default',
      typedConfirmation: live ? checked.ticker : undefined,
      ticket: {
        side: checked.side,
        live,
        lines: orderLines(checked, this.portfolioName()),
      },
    });
    if (!ok) return;
    // REQ-PORT-PRE-14: a large order needs its amount typed back.
    let confirmAmount: number | null = null;
    if (checked.large_order) {
      confirmAmount = await this.largeOrders.ask(checked.large_order);
      if (confirmAmount === null) return;
    }
    const request = this.request();
    if (!request) return;
    const body = confirmAmount === null ? request : { ...request, confirm_amount: confirmAmount };
    this.busy.set(true);
    try {
      const result = await this.api.place(body);
      this.placed.set(result);
      this.preview.set(null);
      if (result.status === 'rejected') {
        // Nothing traded: keep what was typed so the trader can fix and retry.
        this.toasts.error(this.placedText(result), t('Order rejected'));
        this.key = newKey();
        return;
      }
      this.toasts.success(this.placedText(result));
      this.quantity.set('');
      this.reason.set('');
      this.limit.set('');
      this.trigger.set('');
      this.overrideId.set(null);
      this.stop.set('');
      this.target.set('');
      this.plan.set(null);
      this.allowReduce.set(false);
      this.tried.set(false);
      this.key = newKey();
    } catch (err) {
      this.showFailure(err);
    } finally {
      this.busy.set(false);
    }
  }

  /**
   * Let the refused order of your own portfolio through once (REQ-PORT-PRE-11): a fresh
   * code, a reason, then the order is checked again with the override. Only
   * the rule that cut the order most sits out, for this order alone.
   */
  async overrideOnce(): Promise<void> {
    const refused = this.refusal();
    const body = this.request();
    if (!refused || !body || !refused.adjustments.length) return;
    // The override names its portfolio, also when the order goes to the
    // default one and nobody picked it. Known before the code is asked for.
    if (!this.ctx.current()) await this.ctx.load(true);
    const portfolio = this.ctx.current()?.id;
    if (!portfolio) {
      this.failure.set(
        this.ctx.state() === 'failed'
          ? t('Could not load your portfolios. Try again in a moment.')
          : t('Pick a portfolio first.'),
      );
      return;
    }
    const rule = [...refused.adjustments].sort(
      (a, b) => a.adjusted_quantity - b.adjusted_quantity,
    )[0].rule;
    if (!(await this.stepUp.ensure(t('Let one order through once.')))) return;
    const why = await this.confirm.confirmWithReason({
      title: t('Let this order through once?'),
      message: t(
        'The {rule} limit is left out for this one order. Every other check still runs and the limit stays as it is. Your reason is recorded.',
        { rule: ruleLabel(rule) },
      ),
      confirmLabel: t('Let it through once'),
      tone: 'danger',
      reason: { label: msg('Why') },
    });
    if (why === null) return;
    this.busy.set(true);
    try {
      const granted = await this.api.grantOverride({
        portfolio_id: portfolio,
        ticker: body.ticker,
        side: body.side,
        max_quantity: body.quantity,
        rule,
        reason: why,
      });
      this.overrideId.set(granted.id);
      this.refusal.set(null);
    } catch (err) {
      this.failure.set(errorMessage(err));
      return;
    } finally {
      this.busy.set(false);
    }
    await this.place();
  }

  /** What placing does, plus a cut by the risk limits or a halt that lets it through. */
  private confirmText(r: ManualOrderResult, live: boolean): string {
    const parts = [
      live
        ? t('This order goes to your broker with real money.')
        : t('This order trades with pretend money in your paper portfolio.'),
    ];
    if (r.quantity < r.requested_quantity) {
      const cut = formatQuantity(r.quantity);
      const asked = formatQuantity(r.requested_quantity);
      parts.push(
        t('The risk limits cut it to {cut} of the {asked} you asked for.', { cut, asked }),
      );
    }
    if (r.halt) parts.push(tidyMessage(r.halt));
    return parts.join(' ');
  }

  private placedText(r: ManualOrderResult): string {
    const values = {
      quantity: formatQuantity(r.quantity),
      ticker: r.ticker,
      price: formatPrice(r.fill_price ?? r.reference_price, r.currency),
    };
    if (r.duplicate) return t('This order was already placed. {ticker} is unchanged.', values);
    if (r.status === 'filled') {
      return r.side === 'buy'
        ? t('Bought {quantity} {ticker} at {price}.', values)
        : t('Sold {quantity} {ticker} at {price}.', values);
    }
    if (r.status === 'rejected') {
      return t('Order for {ticker} was rejected: {reason}.', {
        ticker: r.ticker,
        reason: brokerClause(r.reason) ?? t('no reason given'),
      });
    }
    return t('Placed the order for {quantity} {ticker}. It is working.', values);
  }

  private showFailure(err: unknown): void {
    this.preview.set(null);
    const onField = serverFieldErrors(err);
    if (onField) {
      this.refusal.set(null);
      this.failure.set(null);
      this.serverErrors.set(onField);
      this.focusFirstError();
      return;
    }
    const refused = refusalOf(err, {
      portfolio: this.portfolioName(),
      currency: this.currency(),
    });
    if (refused) {
      this.refusal.set(refused);
      return;
    }
    this.refusal.set(null);
    if (err instanceof ApiError && err.code === 'large_order_unconfirmed') {
      this.failure.set(
        t('Not placed. This order is larger than usual: review it again and type its amount.'),
      );
      return;
    }
    if (err instanceof ApiError && err.code === 'step_up_required') {
      this.failure.set(t('Not placed. A real-money order needs a fresh code from your app.'));
      return;
    }
    this.failure.set(errorMessage(err));
  }

  /** The errors may sit far above the button on a phone: go to the first. */
  private focusFirstError(): void {
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(),
      { injector: this.injector },
    );
  }

  private request(): ManualOrderRequest | null {
    this.tried.set(true);
    if (Object.keys(this.errors()).length) {
      this.focusFirstError();
      return null;
    }
    const type = this.orderType();
    const side = this.sideField();
    if (!side) return null;
    return {
      ticker: this.tickerField().trim().toUpperCase(),
      side,
      quantity: Number(this.quantity()),
      order_type: type,
      limit_price: usesLimit(type) ? Number(this.limit()) : null,
      trigger_price: isStop(type) ? Number(this.trigger()) : null,
      time_in_force: isStop(type) ? this.tif() : null,
      override_id: this.overrideId(),
      reason: this.reason().trim(),
      allow_reduce: this.allowReduce(),
      client_id: this.key,
      stop_price: optionalPrice(this.stop()),
      target_price: optionalPrice(this.target()),
    };
  }
}
