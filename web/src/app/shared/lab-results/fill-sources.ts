import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { BacktestResult, FillSourcesView } from '../../api/models';
import { formatMoney, formatNumber, formatPercent } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { NA } from '../metrics';
import { numOrNa, pctOrNa } from './result-figures';

interface CompareRow {
  label: string;
  mine: string;
  bars: string;
  change: string;
}

type Num = number | null | undefined;
const isNum = (v: Num): v is number => typeof v === 'number' && Number.isFinite(v);

/** The share of fills per source, in one sentence. */
export function fillShareText(f: FillSourcesView): string {
  const total = f.trades + f.quotes + f.bars;
  if (total === 0) return t('Nothing filled in this test.');
  if (f.trades + f.quotes === 0) {
    return t('No stored trades cover this test, so every fill used the bars.');
  }
  const pct = (v: number | null) => formatPercent(v ?? 0, { digits: 0 });
  return t(
    'Real trades set the price of {trades} of the fills, real quotes {quotes} and the bars {bars}.',
    {
      trades: pct(f.trades_share),
      quotes: pct(f.quotes_share),
      bars: pct(f.bars_share),
    },
  );
}

/** This test beside the same test on bars alone. */
export function compareRows(r: BacktestResult, f: FillSourcesView): CompareRow[] {
  const alone = f.bar_only;
  const costs = r.trade_stats?.costs_paid;
  const change = (a: Num, b: Num, show: (v: number) => string) =>
    isNum(a) && isNum(b) ? show(a - b) : NA;
  const points = (v: number) => formatPercent(v, { signed: true });
  const money = (v: Num) => (isNum(v) ? formatMoney(v, { currency: r.currency }) : NA);
  return [
    {
      label: t('Total return'),
      mine: pctOrNa(r.final_return, true),
      bars: pctOrNa(alone.final_return, true),
      change: change(r.final_return, alone.final_return, points),
    },
    {
      label: t('Sharpe'),
      mine: numOrNa(r.sharpe),
      bars: numOrNa(alone.sharpe),
      change: change(r.sharpe, alone.sharpe, (v) => formatNumber(v, { digits: 2, signed: true })),
    },
    {
      label: t('Max drawdown'),
      mine: pctOrNa(r.max_drawdown),
      bars: pctOrNa(alone.max_drawdown),
      change: change(r.max_drawdown, alone.max_drawdown, points),
    },
    {
      label: t('Costs'),
      mine: money(costs),
      bars: money(alone.costs_paid),
      change: change(costs, alone.costs_paid, (v) =>
        formatMoney(v, { currency: r.currency, signed: true }),
      ),
    },
    {
      label: t('Trades'),
      mine: numOrNa(r.trade_count, 0),
      bars: numOrNa(alone.trade_count, 0),
      change: change(r.trade_count, alone.trade_count, (v) =>
        formatNumber(v, { digits: 0, signed: true }),
      ),
    },
  ];
}

/**
 * An intraday test that filled from stored trades (REQ-LEAD-TICK-4): the
 * share of fills from trades, quotes and bars, and the result next to the
 * same test on bars alone.
 */
@Component({
  selector: 'app-fill-sources',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <section aria-labelledby="fill-sources-title">
      <h3 id="fill-sources-title">{{ 'Where the fills came from' | t }}</h3>
      <p class="share">{{ share() }}</p>
      @if (sources().trades + sources().quotes > 0) {
        <div
          class="table-scroll"
          tabindex="0"
          role="region"
          [attr.aria-label]="'Real trades against bars alone' | t"
        >
          <table class="table">
            <thead>
              <tr>
                <th scope="col">{{ 'Figure' | t }}</th>
                <th scope="col" class="end">{{ 'This test' | t }}</th>
                <th scope="col" class="end">{{ 'Bars alone' | t }}</th>
                <th scope="col" class="end">{{ 'Difference' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (row of rows(); track row.label) {
                <tr>
                  <th scope="row">{{ row.label }}</th>
                  <td class="num end">{{ row.mine }}</td>
                  <td class="num end">{{ row.bars }}</td>
                  <td class="num end">{{ row.change }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    h3 {
      margin-bottom: var(--space-2);
      font-size: var(--text-md);
    }
    .share {
      max-width: 68ch;
      margin-bottom: var(--space-2);
      font-size: var(--text-sm);
    }
    .table {
      max-width: 40rem;
    }
  `,
})
export class FillSources {
  readonly result = input.required<BacktestResult>();
  readonly sources = input.required<FillSourcesView>();
  protected readonly share = computed(() => fillShareText(this.sources()));
  protected readonly rows = computed(() => compareRows(this.result(), this.sources()));
}
