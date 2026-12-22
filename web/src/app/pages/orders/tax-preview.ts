import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import type { TaxPreviewView } from '../../api/models';
import { TaxService } from '../../api/tax.service';
import { formatDate, formatMoney, toneClass, formatQuantity } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** What the preview asks about. */
export interface TaxQuestion {
  ticker: string;
  side: 'buy' | 'sell';
  quantity: number;
  price?: number | null;
  /** The portfolio (default: the picked one). */
  portfolioId?: string | null;
}

const TICKER = /^[A-Z0-9][A-Z0-9._\-^=]{0,31}$/;

/** "Held 2 years, long term" style words for a lot's holding period. */
export function holdingLabel(period: 'short' | 'long'): string {
  return period === 'long' ? t('Long term') : t('Short term');
}

type Lot = TaxPreviewView['lots'][number];

/** When a lot was bought. A UK section 104 holding has no one day. */
export function boughtLabel(lot: Pick<Lot, 'acquired' | 'matching'>): string {
  return lot.matching === 'section_104' ? t('Average cost pool') : formatDate(lot.acquired);
}

/** The holding period, or the UK rule that matched the shares. */
export function heldLabel(lot: Pick<Lot, 'holding_period' | 'matching'>): string {
  switch (lot.matching) {
    case 'section_104':
      return t('Section 104');
    case 'same_day':
      return t('Same day');
    case 'thirty_days':
      return t('Within 30 days');
    case 'later_buy':
      return t('Later buy');
    default:
      return holdingLabel(lot.holding_period);
  }
}

/** Whether the preview has anything to show: lots closed or a warning. */
export function worthShowing(p: TaxPreviewView): boolean {
  return p.lots.length > 0 || !!p.wash_sale_warning;
}

/**
 * The tax side of an order before it is placed: the lots a sell closes under
 * the portfolio's lot method, the gain and holding period, the estimated tax
 * at your configured rate, the after-tax proceeds and a US wash sale warning.
 * Shows nothing for a trade that closes no lot and warns of nothing, and
 * nothing when the estimate fails: it never blocks the ticket.
 */
@Component({
  selector: 'app-tax-preview',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (preview(); as p) {
      <section class="tax panel" [attr.aria-label]="'Tax preview' | t">
        <p class="head">
          <strong class="title">{{ 'Tax preview' | t }}</strong>
          <span class="muted">{{ 'An estimate, not tax advice.' | t }}</span>
          @if (p.price_as_of; as at) {
            <span class="muted">{{ 'At the close of {day}.' | t: { day: day(at) } }}</span>
          }
        </p>
        @if (p.wash_sale_warning; as w) {
          <p class="warning callout" data-tone="warn" role="status">{{ w }}</p>
        }
        @if (p.lots.length) {
          <table class="lots">
            <caption class="visually-hidden">
              {{
                'Lots this order closes' | t
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ 'Bought' | t }}</th>
                <th scope="col" class="end">{{ 'Shares' | t }}</th>
                <th scope="col">{{ 'Held' | t }}</th>
                <th scope="col" class="end">{{ 'Gain' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (lot of p.lots; track $index) {
                <tr>
                  <td [attr.data-label]="'Bought' | t">{{ bought(lot) }}</td>
                  <td [attr.data-label]="'Shares' | t" class="num">{{ num(lot.quantity) }}</td>
                  <td [attr.data-label]="'Held' | t">{{ heldFor(lot) }}</td>
                  <td [attr.data-label]="'Gain' | t" class="num" [class]="tone(lot.gain)">
                    {{ signedMoney(lot.gain, p.currency) }}
                  </td>
                </tr>
              }
            </tbody>
          </table>
          <dl class="sums">
            <div>
              <dt>{{ 'Realised gain' | t }}</dt>
              <dd class="num" [class]="tone(p.realized_gain)">
                {{ signedMoney(p.realized_gain, p.currency) }}
              </dd>
            </div>
            <div>
              <dt>{{ 'Estimated tax' | t }}</dt>
              <dd class="num">{{ money(p.estimated_tax, p.currency) }}</dd>
            </div>
            @if (p.side === 'sell') {
              <div>
                <dt>{{ 'After tax' | t }}</dt>
                <dd class="num">{{ money(p.after_tax_proceeds, p.currency) }}</dd>
              </div>
            }
            <div>
              <dt>{{ "This year's tax" | t }}</dt>
              <dd class="num">
                {{ signedMoney(p.year_tax_change, p.currency) }}
              </dd>
            </div>
          </dl>
        }
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
    }
    /* A panel of its own beside the ticket. */
    .tax {
      display: grid;
      gap: var(--space-3);
      padding: var(--space-4);
      font-size: var(--text-sm);
    }
    @include bp.phone {
      .tax {
        padding: var(--space-3);
      }
    }
    /* Inside a ticket it is an inset well, never a box in a box. */
    :host-context(.ticket) .tax {
      padding: var(--space-3);
      border: 0;
      border-radius: var(--r-ctl);
      background: var(--rule);
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: baseline;
    }
    .warning {
      overflow-wrap: anywhere;
    }
    .lots {
      width: 100%;
      border-collapse: collapse;
    }
    .lots th,
    .lots td {
      height: var(--row-h);
      padding: 0 var(--space-2);
      text-align: left;
      border-bottom: 1px solid var(--rule);
    }
    .lots th {
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: 600;
    }
    .lots th:first-child,
    .lots td:first-child {
      padding-left: 0;
    }
    .lots th:last-child,
    .lots td:last-child {
      padding-right: 0;
    }
    .lots .num {
      text-align: right;
    }
    .sums {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
      gap: var(--space-2);
    }
    .sums {
      margin: 0;
    }
    .sums dt {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .sums dd {
      margin: var(--space-1) 0 0;
    }
    .gain {
      color: var(--up);
    }
    .loss {
      color: var(--down);
    }
    @include bp.phone {
      .lots thead {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip: rect(0 0 0 0);
      }
      .lots tr {
        display: grid;
        grid-template-columns: 1fr 1fr;
        padding: var(--space-1) 0;
        border-bottom: 1px solid var(--rule);
      }
      .lots td {
        height: auto;
        padding: 0;
        border: 0;
      }
      .lots td::before {
        content: attr(data-label) ': ';
        color: var(--ink-2);
      }
      .lots .num {
        text-align: left;
      }
    }
  `,
})
export class TaxPreviewPanel {
  private readonly api = inject(TaxService);

  /** The order to estimate, or null for nothing to show. */
  readonly question = input<TaxQuestion | null>(null);

  // Equal by value: a caller may build a new question object on every
  // change detection, and that must not ask the server again.
  private readonly asked = computed<TaxQuestion | undefined>(
    () => {
      const q = this.question();
      if (!q) return undefined;
      const ticker = q.ticker.trim().toUpperCase();
      if (!TICKER.test(ticker) || !(q.quantity > 0)) return undefined;
      return { ...q, ticker };
    },
    { equal: (a, b) => JSON.stringify(a) === JSON.stringify(b) },
  );

  protected readonly estimate = resource({
    params: () => this.asked(),
    loader: ({ params }) =>
      this.api.preview(
        params.ticker,
        params.side,
        params.quantity,
        params.price ?? null,
        params.portfolioId ?? null,
      ),
  });

  protected readonly preview = computed<TaxPreviewView | null>(() => {
    if (!this.asked() || !this.estimate.hasValue()) return null;
    const p = this.estimate.value();
    return worthShowing(p) ? p : null;
  });

  protected readonly day = formatDate;
  protected readonly bought = boughtLabel;
  protected readonly heldFor = heldLabel;
  protected readonly tone = toneClass;
  protected num(v: number): string {
    return formatQuantity(v);
  }
  protected money(v: number, currency: string): string {
    return formatMoney(v, { currency });
  }
  protected signedMoney(v: number, currency: string): string {
    return formatMoney(v, { currency, signed: true });
  }
}
