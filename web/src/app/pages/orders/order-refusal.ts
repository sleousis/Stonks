import { ChangeDetectionStrategy, Component, input, model } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { RiskAdjustmentView } from '../../api/models';
import { formatMoney, formatNumber, formatQuantity } from '../../core/format/format';
import { ApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ruleNumbersText } from '../../shared/rule-numbers';

/** Why a manual order was not placed, as the ticket shows it. */
export interface OrderRefusal {
  /** The server's reason, ready to show. */
  message: string;
  /** What each risk rule would have done to the order. */
  adjustments: readonly RiskAdjustmentView[];
  /**
   * The smaller quantity the rules allow, when they shrank the order instead
   * of dropping it. Null when nothing smaller would pass.
   */
  allowed: number | null;
  /** Trading is stopped by a halt: the panel links to the halts page. */
  halted?: boolean;
}

/** What the plain words need to know about the order's portfolio. */
export interface RefusalContext {
  /** The portfolio's display name ("Jamie's paper portfolio"). */
  portfolio: string;
  /** The portfolio's currency: the cash the refusal names is in it. */
  currency: string | null;
}

const DEFAULT_CONTEXT: RefusalContext = {
  get portfolio() {
    return t('this portfolio');
  },
  currency: null,
};

/** A 409 `order_refused` as an OrderRefusal, or null for any other failure. */
export function refusalOf(
  err: unknown,
  ctx: RefusalContext = DEFAULT_CONTEXT,
): OrderRefusal | null {
  if (!(err instanceof ApiError) || err.status !== 409 || err.code !== 'order_refused') {
    return null;
  }
  const raw = err.problem['risk_adjustments'];
  const adjustments = Array.isArray(raw) ? (raw as RiskAdjustmentView[]) : [];
  const { message, halted } = plainRefusal(err.message, adjustments, ctx);
  return { message, adjustments, allowed: allowedQuantity(adjustments), halted };
}

/** "10.0" as "10" and "1,234.50" as is: numbers as a trader writes them. */
function plainNumber(raw: string): string {
  const n = Number(raw.replace(/,/g, ''));
  return Number.isFinite(n) ? formatNumber(n) : raw;
}

/** First letter capital, a full stop at the end, no internal ids. */
export function tidyMessage(raw: string): string {
  let text = raw
    .replace(/\s*\((?:portfolio|user)\s+[^)]*\)/gi, '')
    .replace(/\b(\d+)\.0\b/g, '$1')
    .trim();
  if (!text) return t('The order was not placed. Check it and try again.');
  text = text[0].toUpperCase() + text.slice(1);
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/**
 * The server's refusal in plain words for a trader: what went wrong and what
 * to do next, with no rule ids, portfolio ids or float quantities.
 */
export function plainRefusal(
  message: string,
  adjustments: readonly RiskAdjustmentView[],
  ctx: RefusalContext = DEFAULT_CONTEXT,
): { message: string; halted: boolean } {
  const m = message.trim();
  const plain = (text: string) => ({ message: text, halted: false });
  if (/^trading is halted/i.test(m)) {
    return {
      message: t('Trading is stopped for {portfolio}. Resume it to place orders.', {
        portfolio: ctx.portfolio,
      }),
      halted: true,
    };
  }
  const cash = adjustments.some((a) => a.rule === 'cash_buffer' && a.adjusted_quantity <= 0);
  if (/^the risk rules refuse this order/i.test(m)) {
    if (cash || /cash_buffer/.test(m)) {
      const free = formatMoney(0, { currency: ctx.currency });
      return plain(
        t(
          'Not enough cash. You have {free} free, so this buy cannot go through. Sell something first or lower the quantity.',
          { free },
        ),
      );
    }
    return plain(
      t(
        'The risk limits refuse this order. Each limit is listed below. Change the order to fit them.',
      ),
    );
  }
  const allow = /^the risk rules allow ([\d.,]+) of the ([\d.,]+) asked for/i.exec(m);
  if (allow) {
    return plain(
      t(
        'The risk limits allow {allowed} of the {asked} you asked for. Accept the smaller order, or change yours.',
        {
          allowed: plainNumber(allow[1]),
          asked: plainNumber(allow[2]),
        },
      ),
    );
  }
  const side = /^the (stop|target) of a (buy|short sale) must be (below|above)/i.exec(m);
  if (side) {
    const stop = side[1].toLowerCase() === 'stop';
    const buy = side[2].toLowerCase() === 'buy';
    const below = side[3].toLowerCase() === 'below';
    const sentence = buy
      ? stop
        ? below
          ? 'For a buy, the stop goes below the price.'
          : 'For a buy, the stop goes above the price.'
        : below
          ? 'For a buy, the target goes below the price.'
          : 'For a buy, the target goes above the price.'
      : stop
        ? below
          ? 'For a sale, the stop goes below the price.'
          : 'For a sale, the stop goes above the price.'
        : below
          ? 'For a sale, the target goes below the price.'
          : 'For a sale, the target goes above the price.';
    return plain(t(sentence));
  }
  if (/would close a position and open the other way/i.test(m)) {
    return plain(
      t(
        'This order would close your position and open one the other way. Place the close and the new position as two orders.',
      ),
    );
  }
  return plain(tidyMessage(m));
}

/** The quantity left after every rule, when it is above zero and below the ask. */
export function allowedQuantity(adjustments: readonly RiskAdjustmentView[]): number | null {
  if (adjustments.length === 0) return null;
  const asked = Math.max(...adjustments.map((a) => a.original_quantity));
  const left = Math.min(...adjustments.map((a) => a.adjusted_quantity));
  return left > 0 && left < asked ? left : null;
}

const RULE_LABELS: Record<string, string> = {
  cash_buffer: msg('Cash on hand'),
  max_position_weight: msg('Largest position'),
  first_real_orders: msg('First real orders'),
  coin_currency: msg('Currency for coins'),
};

/** A rule id (`max_position_weight`) in plain words ("Largest position"). */
export function ruleLabel(rule: string): string {
  if (RULE_LABELS[rule]) return t(RULE_LABELS[rule]);
  const words = rule.replace(/[_-]+/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : t('A risk rule');
}

/** "Cuts 100 to 40" or "Drops the order", for one rule's adjustment. */
export function adjustmentText(a: RiskAdjustmentView): string {
  if (a.adjusted_quantity <= 0) return t('Drops the order');
  return t('Cuts {from} to {to}', {
    from: formatQuantity(a.original_quantity),
    to: formatQuantity(a.adjusted_quantity),
  });
}

/**
 * A rule's own reason when it reads well, or null for the engine's
 * "quantity 10.0 exceeds cash_buffer room 0.0", which the rule's change says
 * better.
 */
export function ruleReason(a: RiskAdjustmentView): string | null {
  const reason = (a.reason ?? '').trim();
  if (!reason || /\bexceeds\s+\S+\s+room\b/.test(reason)) return null;
  return tidyMessage(reason);
}

/**
 * The refusal of a manual order: the server's reason, each rule's
 * adjustment, and, when the rules would allow a smaller order, the choice to
 * accept it (`allow_reduce`). The host checks the order again when the
 * choice changes.
 *
 *   <app-order-refusal [refusal]="r" [(allowReduce)]="allowReduce" />
 */
@Component({
  selector: 'app-order-refusal',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    <div class="refusal callout" data-tone="loss" role="alert">
      <p class="head callout-title">{{ 'Not placed' | t }}</p>
      <p class="message">{{ refusal().message }}</p>
      @if (refusal().halted) {
        <a class="btn" routerLink="/ops/halts">{{ 'Resume trading' | t }}</a>
      }
      @if (refusal().adjustments.length) {
        <ul class="rules" [attr.aria-label]="'What each rule does' | t">
          @for (a of refusal().adjustments; track $index) {
            <li>
              <span class="rule">{{ label(a.rule) }}</span>
              <span class="change num">{{ text(a) }}</span>
              @if (why(a); as reason) {
                <span class="why">{{ reason }}</span>
              }
              @if (numbers(a); as line) {
                <span class="why num">{{ line }}</span>
              }
            </li>
          }
        </ul>
      }
      @if (refusal().allowed; as allowed) {
        <label class="check">
          <input
            type="checkbox"
            [checked]="allowReduce()"
            (change)="allowReduce.set($any($event.target).checked)"
          />
          {{ 'Accept a smaller order of' | t }} <span class="num">{{ num(allowed) }}</span>
        </label>
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .refusal {
      display: grid;
      gap: var(--space-2);
    }
    .refusal > * + * {
      margin-top: 0;
    }
    .message {
      overflow-wrap: anywhere;
    }
    .btn {
      justify-self: start;
    }
    .rules {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .rules li {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 2px var(--space-3);
      padding-top: var(--space-2);
      border-top: 1px solid color-mix(in srgb, var(--down) 25%, transparent);
    }
    .rule {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .why {
      grid-column: 1 / -1;
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
  `,
})
export class OrderRefusalPanel {
  readonly refusal = input.required<OrderRefusal>();
  readonly allowReduce = model(false);
  protected readonly label = ruleLabel;
  protected readonly text = adjustmentText;
  protected readonly why = ruleReason;
  protected readonly numbers = ruleNumbersText;
  protected readonly num = formatQuantity;
}
