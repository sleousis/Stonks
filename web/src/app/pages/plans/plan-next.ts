import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import type { PlanNextView } from '../../api/models';
import { formatDate, formatMoney, formatPercent, formatPrice } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { sharesText } from './plan-text';

/**
 * What a date will do (REQ-LEAD-EASE-2): when, what it costs, what is
 * carried over and what it will buy at the last prices. The plan page shows
 * it for the next date, the form for the first date before the plan is saved.
 */
@Component({
  selector: 'app-plan-next',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @let n = next();
    <dl class="facts">
      <div>
        <dt>{{ 'When' | t }}</dt>
        <dd class="num">
          {{ date(n.due_date) }}
          @if (n.trade_date !== n.due_date) {
            <span class="muted">{{
              t('worked on {date}, the next open day', { date: date(n.trade_date) })
            }}</span>
          }
          @if (n.skipped) {
            <span class="muted">{{ 'You skipped this date.' | t }}</span>
          }
        </dd>
      </div>
      <div>
        <dt>{{ 'What it costs' | t }}</dt>
        <dd class="num">
          {{ cash(n.amount) }}
          @if (n.minimum_conversion_fee) {
            <span class="muted">{{ conversionLine(n) }}</span>
          }
          @if (n.estimated_fees !== null && n.estimated_fees !== undefined) {
            <span class="muted">{{
              n.conversion_fee
                ? t('plus about {fees} in fees. Together {share} of the amount', {
                    fees: cash(n.estimated_fees),
                    share: pct(n.fee_share),
                  })
                : t('plus about {fees} in fees ({share} of the amount)', {
                    fees: cash(n.estimated_fees),
                    share: pct(n.fee_share),
                  })
            }}</span>
          }
          @if (n.conversion_fee && n.conversion_charged === false) {
            <span class="muted">{{
              'Paper does not charge for changing money. Real money does.' | t
            }}</span>
          }
          @if (n.unknown_currencies?.length) {
            <span class="muted">{{
              t('No exchange rate for {list}, so what changing money costs is not known.', {
                list: n.unknown_currencies!.join(', '),
              })
            }}</span>
          }
          @if (n.fee_warning) {
            <span class="warn" role="note">{{
              n.conversion_fee
                ? ('Costs are above 1% of the amount. Fewer tickers, a larger amount or fewer dates would cost less.'
                  | t)
                : ('Fees are above 1% of the amount. Fewer tickers or a larger amount would cost less.'
                  | t)
            }}</span>
          }
        </dd>
      </div>
      @if (n.standing_order_by; as by) {
        <div>
          <dt>{{ 'Your standing order' | t }}</dt>
          <dd class="num">
            {{ cash(n.amount) }}
            <span class="muted">{{
              t(
                'Set it up at your bank, to leave by {date} at the latest. Stonks never moves money from your bank or card.',
                { date: date(by) }
              )
            }}</span>
          </dd>
        </div>
      }
      @if (!first()) {
        <div>
          <dt>{{ 'Carried over' | t }}</dt>
          <dd class="num">
            {{ cash(n.carried) }}
            <span class="muted">{{
              'Money earlier dates did not spend. It is added to this date.' | t
            }}</span>
          </dd>
        </div>
      }
    </dl>
    @if (n.lines?.length) {
      <table class="lines">
        <caption>
          {{
            'What it will buy' | t
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ 'Ticker' | t }}</th>
            <th scope="col" class="num">{{ 'Quantity' | t }}</th>
            <th scope="col" class="num">{{ 'Price' | t }}</th>
          </tr>
        </thead>
        <tbody>
          @for (line of n.lines ?? []; track line.ticker) {
            <tr>
              <th scope="row">
                <span class="ticker">{{ line.ticker }}</span>
              </th>
              <td class="num">
                @if (line.shares > 0) {
                  {{ shares(line.shares) }}
                } @else {
                  <span class="muted words">{{ line.reason ?? '' | t }}</span>
                }
              </td>
              <td class="num">
                {{ price(line.price) }}
                @if (line.price !== null && line.price !== undefined && line.price_date) {
                  <span class="muted">{{ t('on {date}', { date: date(line.price_date) }) }}</span>
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
      <p class="hint">
        {{ 'Worked out with the last prices. The real list is made on the date.' | t }}
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .facts {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(15rem, 100%), 1fr));
      gap: var(--space-4) var(--space-6);
      margin: 0;
    }
    .facts > div {
      display: grid;
      align-content: start;
      gap: var(--space-1);
    }
    dt {
      font-size: var(--text-sm);
      color: var(--muted);
    }
    dd {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      font-size: var(--text-lg);
    }
    dd .muted,
    dd .warn {
      font-family: var(--font-sans);
      font-size: var(--text-sm);
    }
    /* A figure stays on one line, a sentence beside it wraps. */
    .facts dd,
    .lines .words {
      white-space: normal;
    }
    .warn {
      color: var(--warn);
    }
    .lines {
      width: 100%;
      margin-top: var(--space-5);
      border-collapse: collapse;
    }
    caption {
      padding-bottom: var(--space-2);
      font-weight: var(--weight-semibold);
      text-align: left;
    }
    .lines th,
    .lines td {
      padding: var(--space-2) var(--space-2) var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      text-align: left;
      vertical-align: top;
    }
    .lines .num {
      text-align: right;
    }
    .lines thead .num {
      font-family: var(--font-sans);
      font-size: inherit;
    }
    .lines td .muted {
      display: block;
      font-family: var(--font-sans);
      font-size: var(--text-xs);
    }
    .words {
      font-family: var(--font-sans);
    }
    .hint {
      margin: var(--space-2) 0 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class PlanNext {
  readonly next = input.required<PlanNextView>();
  readonly currency = input.required<string>();
  /** The first date of a plan not saved yet: nothing can be carried over. */
  readonly first = input(false);

  protected readonly t = t;
  protected readonly date = (d: string) => formatDate(d);
  protected readonly cash = (v: number) => formatMoney(v, { currency: this.currency() });
  protected readonly price = (v: number | null | undefined) => formatPrice(v, this.currency());
  protected readonly pct = (v: number | null | undefined) => formatPercent(v ?? null);
  protected readonly shares = sharesText;

  /** The least the date pays to change money, said before the rest (REQ-LEAD-COST-3). */
  protected conversionLine(n: PlanNextView): string {
    const least = this.cash(n.minimum_conversion_fee ?? 0);
    const about = this.cash(n.conversion_fee ?? 0);
    return t(
      'at least {least} to change money, once per currency for the whole date: about {about}',
      { least, about },
    );
  }
}
