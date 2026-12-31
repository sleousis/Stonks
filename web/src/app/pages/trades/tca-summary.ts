import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import type { TcaGroupView, TcaSummaryView } from '../../api/models';
import { strategyDisplayName } from '../../shared/strategy-names';
import { TcaService } from '../../api/tca.service';
import { formatMoney, formatNumber, formatPercent } from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { queryState } from '../../core/router/url-state';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { LeftOutNote, STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { FirstTrade } from '../../shared/ui/first-trade';
import { StatTile } from '../../shared/ui/stat-tile';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { bps1, formatBps, portfolioName } from './trades-format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export type Grouping = 'strategy' | 'ticker' | 'portfolio';

const GROUPINGS: readonly SegmentOption<Grouping>[] = [
  { value: 'strategy', label: msg('By strategy') },
  { value: 'ticker', label: msg('By ticker') },
  { value: 'portfolio', label: msg('By portfolio') },
];

const KEY_LABELS: Record<Grouping, string> = {
  strategy: msg('Strategy'),
  ticker: msg('Ticker'),
  portfolio: msg('Portfolio'),
};

/**
 * Headline trade costs (implementation shortfall, fees, fill rate, the gap
 * to the cost model) and the same figures broken down by strategy, ticker
 * or portfolio.
 */
@Component({
  selector: 'app-tca-summary',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    FirstTrade,
    DataTable,
    Segmented,
    StatTile,
    EmptyState,
    ErrorState,
    LoadingState,
    LeftOutNote,
    StaleNote,
  ],
  styleUrl: './trades.scss',
  template: `
    <section class="totals" aria-labelledby="costs-title">
      <h2 id="costs-title" class="visually-hidden">{{ 'What trading cost' | t }}</h2>
      @if (totals.error(); as err) {
        <app-error-state
          [title]="'Could not load trade costs' | t"
          [error]="err"
          (retry)="totals.reload()"
        />
      } @else if (!totals.hasValue()) {
        <app-loading-state [label]="'Loading trade costs' | t" [rows]="3" />
      } @else if (headline(); as g) {
        <div class="summary-strip" [attr.aria-label]="'Trade cost totals' | t">
          <app-stat-tile
            [label]="'Total cost' | t"
            [value]="totalCost(g)"
            [detail]="'Shortfall plus missed fills' | t"
            [help]="false"
          />
          <app-stat-tile
            [label]="'Shortfall' | t"
            [value]="bps(g.is_bps)"
            [detail]="money(headlineMoney(g).is_cost, totalsCurrency())"
            [help]="false"
          />
          <app-stat-tile
            [label]="'Fees' | t"
            [value]="bps(g.fee_bps)"
            [detail]="'Part of the shortfall' | t"
            [help]="false"
          />
          <app-stat-tile
            [label]="'Orders filled' | t"
            [value]="
              '{filled} of {orders}'
                | t: { filled: count(g.filled_orders), orders: count(g.orders) }
            "
            [detail]="fillRate(g)"
            [help]="false"
          />
          <app-stat-tile
            [label]="'Versus the cost model' | t"
            [value]="bps(g.model_gap_bps)"
            [detail]="'Expected {bps}' | t: { bps: bps(g.expected_bps) }"
            [help]="false"
          />
        </div>
      } @else {
        <!-- One empty state for the page: the cost per order below stays hidden until a trade. -->
        <app-first-trade [message]="'Costs show here after the first filled order.' | t" />
        <!-- The shortfall line shows before the first trade too (old tca-summary.ts:50). -->
        <p class="lead">
          {{
            'Shortfall is the gap between the price when the order was decided and the price actually paid, fees included. Positive figures are costs. A negative figure means the price moved in your favour.'
              | t
          }}
        </p>
      }
      @if (leftOut(); as n) {
        <!-- REQ-BOOKS-TCA-11: orders with no decision price never vanish silently. -->
        <app-left-out-note class="left-out" [text]="leftOutText(n)" />
      }
      @if (noRate(); as text) {
        <app-left-out-note class="left-out" [text]="text" />
      }
      @if (totals.hasValue() && totals.value().fx_stale_day; as old) {
        <app-stale-note class="left-out" [day]="old" [text]="staleRate | t" />
      }
    </section>

    <!-- With no trades yet the totals already say so: no second empty section. -->
    @if (!noTrades()) {
      <div class="cols-facts">
        <section class="page-section section-flush" aria-labelledby="breakdown-title">
          <header class="section-head">
            <h2 id="breakdown-title">{{ 'Breakdown' | t }}</h2>
            <app-segmented [label]="'Group costs' | t" [options]="groupings" [(value)]="grouping" />
          </header>
          <div class="section-body">
            @if (breakdown.error(); as err) {
              <app-error-state
                [title]="'Could not load the breakdown' | t"
                [error]="err"
                (retry)="breakdown.reload()"
              />
            } @else if (!breakdown.hasValue()) {
              <app-loading-state [label]="'Loading the breakdown' | t" [rows]="4" />
            } @else if (breakdown.value().groups.length === 0) {
              <app-empty-state
                [title]="'No trades yet' | t"
                [message]="'Costs appear after the first filled order.' | t"
              />
            } @else {
              @let rows = breakdown.value().groups;
              <app-data-table
                urlKey="costs"
                [caption]="
                  'Trade costs {grouping}' | t: { grouping: groupingLabel().toLowerCase() }
                "
                [rows]="rows"
                [columns]="columns()"
                [rowKey]="rowKey"
                [initialSort]="{ key: 'is_cost', dir: 'desc' }"
              />
            }
          </div>
        </section>
        <aside class="callout reading" [attr.aria-label]="'How to read trade costs' | t">
          <p class="callout-title">{{ 'How to read this' | t }}</p>
          <p class="lead">
            {{
              'Shortfall is the gap between the price when the order was decided and the price actually paid, fees included. Positive figures are costs. A negative figure means the price moved in your favour.'
                | t
            }}
          </p>
          <p>{{ 'A basis point (bps) is one hundredth of a percent.' | t }}</p>
        </aside>
      </div>
    }
  `,
})
export class TcaSummary {
  private readonly tca = inject(TcaService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly groupings = GROUPINGS;
  /** The grouping, kept in the address (`?costs_by=ticker`, REQ-UX-NAV-12). */
  readonly grouping = queryState<Grouping>('costs_by', 'strategy', [
    'strategy',
    'ticker',
    'portfolio',
  ]);

  protected readonly totals = resource({
    params: () => ({ portfolio: this.ctx.selectedId() }),
    loader: () => this.tca.summary({ by: 'all' }),
  });

  protected readonly breakdown = resource({
    params: () => ({ by: this.grouping(), portfolio: this.ctx.selectedId() }),
    loader: ({ params }) => this.tca.summary({ by: params.by }),
  });

  /** The one "all" group, or null when nothing was ordered yet. */
  protected readonly headline = computed<TcaGroupView | null>(() => {
    if (!this.totals.hasValue()) return null;
    const g = this.totals.value().groups[0];
    return g && g.orders > 0 ? g : null;
  });

  /** Orders the totals leave out because they recorded no decision price. */
  protected readonly leftOut = computed(() =>
    this.totals.hasValue() ? (this.totals.value().orders_without_decision ?? 0) : 0,
  );

  protected leftOutText(n: number): string {
    return n === 1
      ? t('1 order has no decision price, so these figures leave it out.')
      : t('{n} orders have no decision price, so these figures leave them out.', {
          n: this.count(n),
        });
  }
  /** Currencies with no rate leave the money figures empty (REQ-BOOKS-ST-2). */
  protected readonly noRate = computed(() => {
    const missing = this.totals.hasValue() ? (this.totals.value().fx_missing ?? []) : [];
    return missing.length
      ? t('Orders in {currencies} have no exchange rate, so there is no total in {base}.', {
          currencies: missing.join(', '),
          base: this.totalsCurrency() ?? '',
        })
      : null;
  });
  protected readonly staleRate = STALE_RATE;

  /** The totals loaded and hold no order: nothing to break down (the page hides the journal too). */
  readonly noTrades = computed(
    () => this.totals.hasValue() && !this.totals.error() && this.headline() === null,
  );

  protected readonly groupingLabel = computed(() =>
    t(GROUPINGS.find((g) => g.value === this.grouping())?.label ?? ''),
  );

  protected readonly columns = computed<TableColumn<TcaGroupView>[]>(() => {
    const by = this.grouping();
    const options = this.ctx.options();
    const view = this.breakdown.hasValue() ? this.breakdown.value() : null;
    const currency = currencyOf(view);
    const inBase = (g: TcaGroupView) => moneyIn(view, g);
    return [
      {
        key: 'key',
        label: KEY_LABELS[by],
        mobile: 'title',
        value: (g) =>
          (by === 'portfolio' ? portfolioName(g.key, options) : null) ??
          (by === 'strategy' && g.key ? strategyDisplayName(g.key) : null) ??
          (g.key || t('None recorded')),
      },
      {
        key: 'is_cost',
        label: msg('Shortfall'),
        format: 'money',
        mobile: 'figure',
        priority: 1,
        value: (g) => inBase(g).is_cost,
        currency: () => currency,
      },
      {
        key: 'is_bps',
        label: msg('Shortfall'),
        sub: 'bps',
        help: 'Shortfall',
        format: 'number',
        digits: 1,
        priority: 1,
        value: (g) => bps1(g.is_bps),
      },
      { key: 'orders', label: msg('Orders'), format: 'integer', measure: true },
      { key: 'filled_orders', label: msg('Filled'), format: 'integer', mobile: 'hide' },
      {
        key: 'fee_bps',
        label: msg('Fees'),
        sub: 'bps',
        help: false,
        format: 'number',
        digits: 1,
        mobile: 'hide',
        value: (g) => bps1(g.fee_bps),
      },
      {
        key: 'opportunity_cost',
        label: msg('Missed fills'),
        format: 'money',
        mobile: 'hide',
        value: (g) => inBase(g).opportunity_cost,
        currency: () => currency,
      },
      {
        key: 'model_gap_bps',
        label: msg('Versus model'),
        sub: 'bps',
        help: false,
        format: 'number',
        digits: 1,
        mobile: 'hide',
        value: (g) => bps1(g.model_gap_bps),
      },
    ];
  });

  protected readonly rowKey = (g: TcaGroupView) => g.key;

  protected bps(value: number | null | undefined): string {
    return formatBps(value);
  }

  /** The totals' currency: the portfolio's base currency when the server converted. */
  protected readonly totalsCurrency = computed(() =>
    currencyOf(this.totals.hasValue() ? this.totals.value() : null),
  );

  protected headlineMoney(g: TcaGroupView): GroupMoney {
    return moneyIn(this.totals.hasValue() ? this.totals.value() : null, g);
  }

  protected totalCost(g: TcaGroupView): string {
    const m = this.headlineMoney(g);
    const total =
      m.is_cost == null || m.opportunity_cost == null ? null : m.is_cost + m.opportunity_cost;
    return this.money(total, this.totalsCurrency());
  }

  protected money(value: number | null | undefined, currency?: string | null): string {
    return formatMoney(value, { currency });
  }

  protected count(value: number): string {
    return formatNumber(value, { digits: 0 });
  }

  protected fillRate(g: TcaGroupView): string {
    return g.orders > 0
      ? t('{pct} filled', { pct: formatPercent(g.filled_orders / g.orders, { digits: 0 }) })
      : '';
  }
}

interface GroupMoney {
  is_cost: number | null;
  opportunity_cost: number | null;
}

/** The currency of a summary's money: its base currency once the server converts. */
function currencyOf(view: TcaSummaryView | null): string | null {
  return view?.base_currency ?? null;
}

/**
 * A group's money in the base currency (each order converted at its day's
 * rate, null when a rate is missing). An older server without the base
 * figures keeps the raw sums.
 */
function moneyIn(view: TcaSummaryView | null, g: TcaGroupView): GroupMoney {
  if (!view?.base_currency) return { is_cost: g.is_cost, opportunity_cost: g.opportunity_cost };
  const base = (view.groups_base ?? []).find((m) => m.key === g.key);
  return { is_cost: base?.is_cost ?? null, opportunity_cost: base?.opportunity_cost ?? null };
}
