import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import type { PortfolioGreeksView, UnderlyingGreeksView } from '../../api/models';
import { RiskService } from '../../api/risk.service';
import { formatDate, formatMoney, formatNumber, formatQuantity } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { LeftOutNote } from '../../shared/ui/figure-notes';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/** The four summed figures, each with what it means in one plain sentence. */
const FIGURES: readonly {
  key: 'dollar_delta' | 'dollar_gamma' | 'vega' | 'theta';
  label: string;
  hint: string;
}[] = [
  {
    key: 'dollar_delta',
    label: msg('Dollar delta'),
    hint: msg('The portfolio moves like this much stock.'),
  },
  {
    key: 'dollar_gamma',
    label: msg('Dollar gamma'),
    hint: msg('How much dollar delta changes when prices rise 1%.'),
  },
  {
    key: 'vega',
    label: msg('Vega'),
    hint: msg('Gain or loss when expected volatility rises one point.'),
  },
  {
    key: 'theta',
    label: msg('Theta'),
    hint: msg('Gain or loss from one more day passing.'),
  },
];

/**
 * The option risk of one portfolio (REQ-ADV-OPTRISK-5): summed dollar
 * delta, gamma, vega and theta, then the same per underlying. Positions
 * that could not be priced are named, never guessed. A portfolio with no
 * options gets one sentence.
 */
@Component({
  selector: 'app-greeks-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, ErrorState, LoadingState, LeftOutNote],
  template: `
    <section class="page-section" aria-labelledby="greeks-title">
      <header class="section-head">
        <h2 id="greeks-title">{{ 'Option risk' | t }}</h2>
        @if (view()?.option_positions && view()?.as_of; as day) {
          <span class="muted num head-note">{{ day }}</span>
        }
      </header>
      <div class="section-body">
        @if (greeks.error(); as err) {
          <app-error-state
            [title]="'Could not load the option risk' | t"
            [error]="err"
            (retry)="greeks.reload()"
          />
        } @else if (!greeks.hasValue()) {
          <app-loading-state [label]="'Loading the option risk' | t" [rows]="3" />
        } @else {
          @let g = greeks.value();
          @if (g.option_positions === 0) {
            <p class="muted">{{ 'This portfolio holds no options.' | t }}</p>
          } @else {
            <dl class="greeks">
              @for (f of figures; track f.key) {
                <div>
                  <dt>{{ f.label | t }}</dt>
                  <dd class="num">{{ money(g[f.key]) }}</dd>
                  <dd class="hint">{{ f.hint | t }}</dd>
                </div>
              }
            </dl>
            @if (g.unknown.length) {
              <app-left-out-note [text]="leftOut(g.unknown)" />
            }
            @if (g.by_underlying.length) {
              <app-data-table
                urlKey="greeks"
                [caption]="'Option risk per underlying' | t"
                [rows]="g.by_underlying"
                [columns]="columns"
                [rowKey]="key"
              />
            }
            @if (g.oldest_quote; as day) {
              <p class="hint">
                {{
                  'From our own pricing model. The oldest option quote is from {day}.'
                    | t: { day: date(day) }
                }}
              </p>
            }
          }
        }
      </div>
    </section>
  `,
  styles: `
    .greeks {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(11rem, 100%), 1fr));
      gap: var(--space-3) var(--space-4);
      margin: 0 0 var(--space-4);
    }
    dt {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    dd {
      margin: var(--space-1) 0 0;
      overflow-wrap: anywhere;
    }
    dd.num {
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    .callout {
      margin-bottom: var(--space-3);
      overflow-wrap: anywhere;
    }
  `,
})
export class GreeksCard {
  private readonly api = inject(RiskService);

  /** The picked portfolio; it only makes the card read again on a change. */
  readonly portfolio = input.required<string | null>();

  readonly greeks = resource({
    params: () => ({ portfolio: this.portfolio() }),
    loader: () => this.api.greeks(),
  });

  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.greeks);
  }
  protected readonly view = computed<PortfolioGreeksView | null>(() =>
    this.greeks.hasValue() ? this.greeks.value() : null,
  );
  protected readonly figures = FIGURES;
  private readonly currency = () => this.view()?.base_currency;
  protected readonly money = (v: number) => formatMoney(v, { currency: this.currency() });
  protected readonly leftOut = (names: readonly string[]) =>
    t('{n} left out, because there is no price, quote or exchange rate: {names}.', {
      n: names.length,
      names: names.join(', '),
    });
  protected readonly date = formatDate;
  protected readonly key = (r: UnderlyingGreeksView) => r.underlying;

  protected readonly columns: readonly TableColumn<UnderlyingGreeksView>[] = [
    { key: 'underlying', label: msg('Underlying'), mobile: 'title', priority: 1, hoist: 'never' },
    {
      key: 'dollar_delta',
      label: msg('Dollar delta'),
      format: 'money',
      mobile: 'figure',
      priority: 1,
      currency: this.currency,
    },
    {
      key: 'dollar_gamma',
      label: msg('Dollar gamma'),
      format: 'money',
      currency: this.currency,
    },
    { key: 'vega', label: msg('Vega'), format: 'money', currency: this.currency },
    { key: 'theta', label: msg('Theta'), format: 'money', currency: this.currency },
    {
      key: 'option_positions',
      label: msg('Holdings'),
      value: (r) =>
        t('{shares} shares, {options} option positions', {
          shares: formatQuantity(r.shares),
          options: formatNumber(r.option_positions, { digits: 0 }),
        }),
    },
  ];
}
