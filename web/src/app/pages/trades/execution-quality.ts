import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { ExecutionQualityView, QualityGroupView } from '../../api/models';
import { TcaService } from '../../api/tca.service';
import { formatNumber, formatPercent, isoDay } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { monthName } from '../journal/journal-format';
import { bps1 } from './trades-format';

const MONTHS_BACK = 24;

const KINDS: Record<QualityGroupView['kind'], string> = {
  limit_on_open: msg('Limit on open'),
  collared_limit: msg('Limit with a price collar'),
  limit: msg('Limit you set'),
  stop: msg('Stop'),
  algo: msg('Algo'),
  market: msg('Market'),
};

/** The last two years as "2026-03", the running month first. */
export function recentMonths(now = new Date()): string[] {
  const [year, month] = isoDay(now).split('-').map(Number);
  const latest = year * 12 + month - 1;
  return Array.from({ length: MONTHS_BACK }, (_, i) => {
    const m = latest - i;
    return `${Math.floor(m / 12)}-${String((m % 12) + 1).padStart(2, '0')}`;
  });
}

/** An order type in words, an algo with its name. */
export function kindLabel(g: Pick<QualityGroupView, 'kind' | 'algo'>): string {
  if (g.kind === 'algo' && g.algo) return t('Algo: {name}', { name: g.algo.toUpperCase() });
  return t(KINDS[g.kind] ?? g.kind);
}

/**
 * One month's orders by order type (REQ-EXEC-TCA-3): how much of each was
 * filled, whether the price beat the market it met, and the cost against
 * the cost model. The last finished month shows first.
 */
@Component({
  selector: 'app-execution-quality',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, EmptyState, ErrorState, LoadingState],
  styleUrl: './trades.scss',
  template: `
    <section class="page-section section-flush" aria-labelledby="quality-title">
      <header class="section-head">
        <h2 id="quality-title">{{ 'How your orders were filled' | t }}</h2>
        <div class="field">
          <label class="visually-hidden" for="quality-month">{{ 'Month' | t }}</label>
          <select id="quality-month" class="input" (change)="month.set($any($event.target).value)">
            @for (key of months; track key) {
              <option [value]="key" [selected]="key === month()">{{ name(key) }}</option>
            }
          </select>
        </div>
      </header>
      <div class="section-body">
        @if (report.error(); as err) {
          <app-error-state
            [title]="'Could not load this month' | t"
            [error]="err"
            (retry)="report.reload()"
          />
        } @else if (!report.hasValue()) {
          <app-loading-state [label]="'Loading this month' | t" [rows]="4" />
        } @else {
          @let r = report.value();
          @if (r.groups.length === 0) {
            <app-empty-state
              [title]="'No orders to measure this month' | t"
              [message]="'Pick another month to see how its orders were filled.' | t"
            />
          } @else {
            <p class="lead">
              {{
                r.series === 'live'
                  ? ('Real money, in {currency}.' | t: { currency: r.base_currency })
                  : ('Paper money, in {currency}.' | t: { currency: r.base_currency })
              }}
              {{
                'A better price means you bought lower or sold higher than the market offered when the order arrived.'
                  | t
              }}
            </p>
            <app-data-table
              [caption]="'Orders by type, {month}' | t: { month: name(r.month) }"
              [rows]="r.groups"
              [columns]="columns"
              [rowKey]="rowKey"
            />
          }
          @for (line of notes(); track line) {
            <p class="lead left-out">{{ line }}</p>
          }
        }
      </div>
    </section>
  `,
})
export class ExecutionQuality {
  private readonly tca = inject(TcaService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly months = recentMonths();
  readonly month = signal(this.months[1]);
  protected readonly name = monthName;

  protected readonly report = resource({
    params: () => ({ month: this.month(), portfolio: this.ctx.selectedId() }),
    loader: ({ params }) => this.tca.quality(params.month),
  });

  /** What the figures leave out, so a gap is never silent. */
  protected readonly notes = computed(() =>
    this.report.hasValue() ? leftOut(this.report.value()) : [],
  );

  protected readonly rowKey = (g: QualityGroupView) => g.key;

  protected readonly columns: TableColumn<QualityGroupView>[] = [
    { key: 'key', label: msg('Order type'), mobile: 'title', value: (g) => kindLabel(g) },
    { key: 'orders', label: msg('Orders'), format: 'integer', hoist: 'never' },
    {
      key: 'fill_rate',
      label: msg('Filled'),
      help: false,
      mobile: 'figure',
      hoist: 'never',
      value: (g) =>
        g.fill_rate == null ? null : formatPercent(g.fill_rate, { digits: 0, signed: false }),
    },
    {
      key: 'improvement_bps',
      label: msg('Better price'),
      sub: 'bps',
      help: false,
      format: 'number',
      digits: 1,
      hoist: 'never',
      value: (g) => bps1(g.improvement_bps),
    },
    {
      key: 'is_bps',
      label: msg('Shortfall'),
      sub: 'bps',
      help: 'Shortfall',
      format: 'number',
      digits: 1,
      hoist: 'never',
      value: (g) => bps1(g.is_bps),
    },
    {
      key: 'model_gap_bps',
      label: msg('Versus model'),
      sub: 'bps',
      help: false,
      format: 'number',
      digits: 1,
      hoist: 'never',
      value: (g) => bps1(g.model_gap_bps),
    },
  ];
}

function leftOut(r: ExecutionQualityView): string[] {
  const count = (n: number) => formatNumber(n, { digits: 0 });
  const out: string[] = [];
  if (!r.complete) out.push(t('This month is still running.'));
  if (r.other_series_orders > 0) {
    out.push(
      r.series === 'live'
        ? t('Paper orders of this month, left out: {n}.', { n: count(r.other_series_orders) })
        : t('Real-money orders of this month, left out: {n}.', {
            n: count(r.other_series_orders),
          }),
    );
  }
  if (r.orders_without_decision > 0) {
    out.push(
      t('Orders with no decision price, left out: {n}.', { n: count(r.orders_without_decision) }),
    );
  }
  if (r.fx_missing?.length) {
    out.push(
      t('Orders left out until an exchange rate for {currencies} is loaded: {n}.', {
        currencies: r.fx_missing.join(', '),
        n: count(r.fx_missing_orders ?? 0),
      }),
    );
  }
  return out;
}
