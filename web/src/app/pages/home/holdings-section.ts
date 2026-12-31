import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';

import { TickerName } from '../../shared/ticker/ticker-name';
import { oldestDay } from '../../core/format/data-day';
import {
  MISSING,
  formatDate,
  formatMoney,
  formatNumber,
  formatPercent,
  formatQuantity,
  toneClass,
  formatPrice,
} from '../../core/format/format';
import { AsOf, EmptyState, PartialNote } from '../../shared/ui/states';
import { LivePrice } from '../../shared/ui/live-price';
import { ValueText } from '../../shared/ui/value-text';
import { t } from '../../core/i18n/translate';
import { HomeStore } from './home-store';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const TOP_HOLDINGS = 8;

/**
 * Holdings on Today: the biggest positions first, each with its quantity,
 * last price, value, return and a weight bar (a 4px accent bar, no track).
 * On a phone each row becomes a list item: the ticker and quantity left,
 * the value and return right.
 */
@Component({
  selector: 'app-holdings-section',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TickerName,
    TranslatePipe,
    RouterLink,
    AsOf,
    EmptyState,
    PartialNote,
    ValueText,
    LivePrice,
  ],
  template: `
    @if (book()) {
      <section class="page-section" aria-labelledby="home-holdings">
        <header class="section-head">
          <h2 id="home-holdings">
            {{ 'Holdings' | t }}
            @if (count()) {
              <span class="count num">{{ count() }}</span>
            }
          </h2>
          <a routerLink="/orders" class="text-link">{{ 'See orders' | t }}</a>
        </header>
        @if (holdings().length === 0) {
          <div class="section-body">
            <app-empty-state
              compact
              [title]="'No holdings yet' | t"
              [message]="'Holdings show here after your first paper or automatic trade.' | t"
            />
          </div>
        } @else {
          <div class="grid head" aria-hidden="true">
            <span>{{ 'Ticker' | t }}</span>
            <span class="r">{{ 'Qty' | t }}</span>
            <span class="r wide">{{ 'Last' | t }}</span>
            <span class="r">{{ 'Value' | t }}</span>
            <span class="r">{{ 'Return' | t }}</span>
            <span class="r wide">{{ 'Weight' | t }}</span>
          </div>
          <ul class="holdings" [attr.aria-label]="'Holdings' | t">
            @for (h of holdings(); track h.ticker) {
              <li class="grid">
                <span class="name">
                  <span class="ticker">{{ h.ticker }}</span>
                  <app-ticker-name [ticker]="h.ticker" />
                  @if (h.part) {
                    <span class="part">{{
                      'Sell this part at your broker: {n}' | t: { n: h.part }
                    }}</span>
                  }
                </span>
                @if (h.gone) {
                  <span class="gone">
                    <strong>{{ 'No longer trading' | t }}</strong>
                    @if (h.lastPrice) {
                      <span>
                        {{ 'Last price' | t }} <span class="num">{{ h.lastPrice }}</span>,
                        <span class="num">{{ h.lastDay }}</span>
                      </span>
                    }
                  </span>
                }
                <span class="qty num r">{{ h.quantity }}</span>
                <!-- The latest price when there is one, else the close the value uses. -->
                <span class="last r">
                  @if (!h.gone) {
                    <app-live-price class="now" [moneyUnit]="true" [ticker]="h.ticker" />
                  }
                  <span class="num closed">{{ h.price }}</span>
                </span>
                <span class="value num r"><app-value [text]="h.value" /></span>
                <span class="pnl num r" [class]="h.tone">{{ h.pnl }}</span>
                <span class="weight r wide">
                  @if (h.weight !== null) {
                    <span class="bar" [style.width.rem]="h.bar * 0.045" aria-hidden="true"></span>
                    <span class="num">{{ h.weightText }}</span>
                  }
                </span>
              </li>
            }
          </ul>
          <app-partial-note [missing]="unpriced()" [total]="count()" [note]="unpricedNote()" />
          <app-as-of class="as-of" [day]="priceDay()" />
          @if (more() > 0) {
            <a routerLink="/insights" class="text-link more">{{
              'And {n} more on Insights' | t: { n: more() }
            }}</a>
          }
        }
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    .as-of {
      margin-top: var(--space-3);
    }
    :host {
      display: block;
      min-width: 0;
    }
    .grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 8.5rem 10rem 7.5rem 5rem 8.5rem;
      column-gap: var(--space-4);
      align-items: center;
    }
    .head {
      min-height: 36px;
      border-bottom: 1px solid var(--rule);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
    }
    .holdings {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .holdings li {
      min-height: var(--row-h);
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-md);
    }
    .holdings li:has(.gone) {
      padding-block: var(--space-3);
    }
    .r {
      text-align: right;
    }
    .name {
      min-width: 0;
    }
    .ticker {
      font-weight: var(--weight-bold);
      overflow-wrap: anywhere;
    }
    /* A second line under the ticker, across the row: the last price a name
       that no longer trades keeps, and its day (REQ-LEAD-BRK-14). */
    .gone {
      grid-column: 1 / -1;
      grid-row: 2;
      display: flex;
      flex-wrap: wrap;
      column-gap: var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .gone strong {
      color: var(--warn);
      font-weight: var(--weight-medium);
    }
    /* A part below one share the broker's API does not sell (REQ-LEAD-BUY-10). */
    .part {
      display: block;
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
    }
    /* The price over its age, in one column. */
    .now {
      flex-direction: column;
      align-items: flex-end;
      gap: 0;
    }
    .now:has(*) + .closed {
      display: none;
    }
    .weight {
      display: flex;
      align-items: center;
      justify-content: flex-end;
      gap: var(--space-2);
    }
    .bar {
      min-width: 2px;
      height: 4px;
      border-radius: 2px;
      background: var(--accent);
    }
    .more {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
      font-size: var(--text-md);
    }
    /* Tablets and below: the weight steps aside, and the last price goes under
       the ticker. */
    @include bp.below-desktop {
      .grid {
        grid-template-columns: minmax(0, 1fr) 8.5rem 7.5rem 5rem;
      }
      /* A name that no longer trades shows its last price and day there instead. */
      .holdings li:has(.gone) .last {
        display: none;
      }
      .holdings .last {
        grid-column: 1 / -1;
        grid-row: 2;
        text-align: left;
      }
      .holdings li {
        padding: var(--space-2) 0;
        row-gap: 2px;
      }
      .holdings .now {
        flex-direction: row;
        align-items: baseline;
        gap: var(--space-2);
        color: var(--ink-2);
        font-size: var(--text-sm);
      }
      .holdings .closed {
        color: var(--muted);
        font-size: var(--text-sm);
      }
      .wide {
        display: none;
      }
    }
    /* Phones: a list item, ticker and quantity left, value and return right. */
    @include bp.phone {
      .head {
        display: none;
      }
      .holdings li {
        grid-template-columns: minmax(0, 1fr) auto;
        grid-template-areas: 'ticker value' 'qty pnl' 'last last' 'gone gone';
        gap: 2px var(--space-3);
        padding: var(--space-3) 0;
      }
      .holdings .last {
        grid-area: last;
      }
      .name {
        grid-area: ticker;
      }
      .qty {
        grid-area: qty;
        text-align: left;
        color: var(--muted);
        font-size: var(--text-sm);
      }
      .gone {
        grid-area: gone;
      }
      .value {
        grid-area: value;
        font-size: var(--text-lead);
      }
      .pnl {
        grid-area: pnl;
        font-size: var(--text-sm);
      }
    }
  `,
})
export class HoldingsSection {
  private readonly store = inject(HomeStore);

  constructor() {
    this.store.need('portfolio');
  }

  protected readonly book = computed(() =>
    this.store.portfolio.hasValue() ? this.store.portfolio.value() : null,
  );
  private readonly sorted = computed(() =>
    [...(this.book()?.positions ?? [])].sort(
      (a, b) => (b.market_value ?? 0) - (a.market_value ?? 0),
    ),
  );
  /** Holdings with no price: counted and named, never a blank (REQ-UX-PAGE-10). */
  protected readonly unpriced = computed(() =>
    this.sorted()
      .filter((p) => p.market_value == null)
      .map((p) => p.ticker),
  );
  protected readonly unpricedNote = computed(() =>
    t('They have no price yet, so the total leaves them out.'),
  );
  /**
   * The oldest price among the holdings, so the date covers them all. A name
   * that no longer trades shows its own last day in its row instead.
   */
  protected readonly priceDay = computed(() =>
    oldestDay(
      this.sorted()
        .filter((p) => !p.not_trading)
        .map((p) => p.price_date),
    ),
  );
  protected readonly count = computed(() => this.sorted().length);
  private readonly maxWeight = computed(() =>
    Math.max(0, ...this.sorted().map((p) => Math.abs(p.weight ?? 0))),
  );
  /** The biggest ones, and every one that no longer trades, however small. */
  private readonly shown = computed(() =>
    this.sorted().filter((p, i) => i < TOP_HOLDINGS || p.not_trading),
  );
  protected readonly holdings = computed(() => {
    const currency = this.book()?.currency ?? undefined;
    const top = this.maxWeight() || 1;
    return this.shown().map((p) => ({
      ticker: p.ticker,
      gone: !!p.not_trading,
      lastPrice: p.price == null ? '' : formatPrice(p.price, p.currency ?? currency),
      lastDay: formatDate(p.price_date),
      // Paper rounds to two decimals (NB-14). A part to sell elsewhere needs the exact number.
      quantity:
        p.quantity === 1
          ? t('1 share')
          : t('{n} shares', {
              n: p.sell_at_broker ? formatQuantity(p.quantity) : formatNumber(p.quantity),
            }),
      part: p.sell_at_broker ? formatQuantity(p.sell_at_broker) : null,
      price: p.price == null ? '' : formatPrice(p.price, p.currency ?? currency),
      value:
        p.market_value == null
          ? MISSING
          : formatMoney(p.market_value, { currency: p.currency ?? currency }),
      pnl:
        p.unrealized_pnl_pct == null ? '' : formatPercent(p.unrealized_pnl_pct, { signed: true }),
      tone: toneClass(p.unrealized_pnl_pct),
      weight: p.weight,
      weightText: p.weight == null ? '' : formatPercent(p.weight, { digits: 0 }),
      bar: p.weight == null ? 0 : (Math.abs(p.weight) / top) * 100,
    }));
  });
  protected readonly more = computed(() => Math.max(0, this.count() - this.shown().length));
}
