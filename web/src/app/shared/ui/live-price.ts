import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import {
  formatDate,
  formatDateTime,
  formatPercent,
  formatPrice,
  formatTime,
  toneClass,
} from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import {
  type LatestPrice,
  LivePricesService,
  inMoneyUnit,
} from '../../core/live/live-prices.service';

/** "Real time, Cboe only, 3 s ago", "Price from 15:31, Cboe only" or "Close of 11 Dec 2026". */
export function priceAge(p: LatestPrice): string {
  if (p.state === 'close') return t('Close of {date}', { date: formatDate(p.at) });
  const from =
    p.origin === 'broker' ? t('your broker') : p.venue ? t('{venue} only', { venue: p.venue }) : '';
  if (p.state === 'live') {
    return from
      ? t('Real time, {source}, {n} s ago', { source: from, n: p.age })
      : t('Real time, {n} s ago', { n: p.age });
  }
  const time = formatTime(p.at);
  return from
    ? t('Price from {time}, {source}', { time, source: from })
    : t('Price from {time}', { time });
}

/**
 * The latest price of one ticker with its age and where it comes from
 * (REQ-LEAD-LIVE-5), wherever a price is read: holdings, lists, a chart, the
 * order ticket. `part="age"` leaves the figure to the page. The words are
 * plain ink and never say Live: that word, its stamp and brass belong to real
 * money (docs/design/vocabulary.md).
 */
@Component({
  selector: 'app-live-price',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (latest(); as p) {
      @if (part() === 'both') {
        <span class="price num">{{ figure() }}</span>
        @if (withChange() && p.change !== null) {
          <span class="change num" [class]="tone()">{{ change() }}</span>
        }
      }
      <span class="age" [attr.data-state]="p.state" [title]="exact()">{{ age() }}</span>
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 2px var(--space-2);
      min-width: 0;
    }
    :host:not(:has(*)) {
      display: none;
    }
    /* Words, also inside a cell of mono figures. */
    .age {
      color: var(--muted);
      font-family: var(--font-sans);
      font-weight: var(--weight-regular);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
    }
    .age[data-state='live'] {
      color: var(--ink-2);
    }
  `,
})
export class LivePrice {
  readonly ticker = input.required<string>();
  /** `age`: only the words, for a page that shows the figure itself. */
  readonly part = input<'both' | 'age'>('both');
  /** The change since the last close, beside a price newer than it. */
  readonly withChange = input(false);
  /** Pounds for a price the market quotes in pence, beside amounts of money. */
  readonly moneyUnit = input(false);

  private readonly prices = inject(LivePricesService);
  protected readonly latest = this.prices.of(this.ticker);

  constructor() {
    this.prices.watch(computed(() => [this.ticker()]));
  }

  protected readonly figure = computed(() => {
    const p = this.latest();
    if (!p) return '';
    const [price, currency] = this.moneyUnit()
      ? inMoneyUnit(p.price, p.currency)
      : [p.price, p.currency];
    return formatPrice(price, currency);
  });
  protected readonly change = computed(() =>
    formatPercent(this.latest()?.change, { signed: true }),
  );
  protected readonly tone = computed(() => toneClass(this.latest()?.change));
  protected readonly age = computed(() => {
    const p = this.latest();
    return p ? priceAge(p) : '';
  });
  /** The exact moment, for a pointer. */
  protected readonly exact = computed(() => {
    const p = this.latest();
    return !p || p.state === 'close' ? null : formatDateTime(p.at);
  });
}
