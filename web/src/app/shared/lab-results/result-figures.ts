import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import type {
  BacktestResult,
  BenchmarkStatsView,
  EquityPoint,
  TradeStatsView,
} from '../../api/models';
import { formatMoney, formatNumber, formatPercent, toneClass } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { NA } from '../metrics';
import { HelpTip } from '../ui/help-tip';
import { ValueText } from '../ui/value-text';

/**
 * Figures for backtest and lab-run results, kept pure so the null handling
 * is easy to test. The API sends non-finite values as `null`: they read as
 * the one empty mark, read out as "Not available", never as 0.
 */
export interface Figure {
  label: string;
  value: string;
  /** Glossary term for the help tip; defaults to the label. */
  help?: string;
  tone?: 'gain' | 'loss' | '';
}

type Num = number | null | undefined;

function finite(v: Num): v is number {
  return typeof v === 'number' && Number.isFinite(v);
}

export function pctOrNa(v: Num, signed = false): string {
  return finite(v) ? formatPercent(v, { signed }) : NA;
}

export function numOrNa(v: Num, digits = 2): string {
  return finite(v) ? formatNumber(v, { digits }) : NA;
}

function moneyOrNa(v: Num, currency: string | null | undefined): string {
  return finite(v) ? formatMoney(v, { currency, signed: true }) : NA;
}

function barsOrNa(v: Num, digits = 0): string {
  if (!finite(v)) return NA;
  const n = formatNumber(v, { digits });
  return v === 1 ? t('{n} bar', { n }) : t('{n} bars', { n });
}

function multipleOrNa(v: Num): string {
  return finite(v) ? `${formatNumber(v, { digits: 2 })}×` : NA;
}

/** Risk beyond Sharpe and max drawdown. */
export function riskFigures(r: BacktestResult): Figure[] {
  return [
    { label: 'Sortino', value: numOrNa(r.sortino) },
    { label: 'Calmar', value: numOrNa(r.calmar) },
    { label: msg('Ulcer index'), value: numOrNa(r.ulcer_index, 3) },
    { label: 'VaR 95%', value: pctOrNa(r.var_95), help: 'var' },
    { label: 'ES 95%', value: pctOrNa(r.es_95), help: 'expected_shortfall' },
    {
      label: msg('Longest drawdown'),
      value: barsOrNa(r.max_dd_duration_bars),
      help: 'drawdown_duration',
    },
  ];
}

/** Trade-level statistics over closed round trips. */
export function tradeFigures(s: TradeStatsView, currency: string | null | undefined): Figure[] {
  const trades =
    s.n_open > 0
      ? t('{n} + {open} open', { n: formatNumber(s.n_trades, { digits: 0 }), open: s.n_open })
      : null;
  return [
    {
      label: msg('Trades'),
      value: trades ?? formatNumber(s.n_trades, { digits: 0 }),
    },
    { label: msg('Win rate'), value: pctOrNa(s.win_rate, false) },
    {
      label: msg('Expectancy'),
      value: moneyOrNa(s.expectancy, currency),
      tone: toneClass(s.expectancy),
    },
    // No losing trades makes the ratio unbounded; the API sends null.
    { label: msg('Payoff ratio'), value: numOrNa(s.payoff_ratio) },
    { label: msg('Avg holding time'), value: barsOrNa(s.avg_bars_held, 1), help: 'holding_time' },
    { label: msg('Turnover'), value: multipleOrNa(s.turnover_annual), help: 'turnover' },
    { label: msg('Cost drag'), value: pctOrNa(s.cost_drag_annual), help: 'cost_drag' },
  ];
}

/** The strategy against its benchmark. */
export function benchmarkFigures(b: BenchmarkStatsView): Figure[] {
  return [
    {
      label: msg('Excess CAGR'),
      value: pctOrNa(b.excess_cagr, true),
      tone: toneClass(b.excess_cagr),
    },
    { label: 'Alpha', value: pctOrNa(b.alpha_annual, true), help: 'alpha' },
    { label: 'Beta', value: numOrNa(b.beta) },
    { label: msg('Information ratio'), value: numOrNa(b.information_ratio) },
    { label: msg('Up capture'), value: multipleOrNa(b.up_capture), help: 'capture_ratio' },
    { label: msg('Down capture'), value: multipleOrNa(b.down_capture), help: 'capture_ratio' },
    { label: msg('Tracking error'), value: pctOrNa(b.tracking_error) },
    { label: msg('Benchmark CAGR'), value: pctOrNa(b.benchmark_cagr, true), help: 'cagr' },
  ];
}

/** "SPY.US", "Equal-weight universe (4 tickers)". */
export function benchmarkName(b: BenchmarkStatsView): string {
  if (b.spec.toUpperCase() === 'EW' || b.name.toUpperCase() === 'EW') {
    const n = b.members?.length ?? 0;
    return n ? t('Equal-weight universe ({n} tickers)', { n }) : t('Equal-weight universe');
  }
  return b.name || b.spec;
}

/** Values rebased so the first point is `base` (both lines start at 100). */
export function rebase(points: readonly EquityPoint[], base = 100): number[] {
  const first = points.find((p) => finite(p.value) && p.value !== 0)?.value;
  if (!first) return points.map(() => base);
  return points.map((p) => (p.value / first) * base);
}

/**
 * A grid of labelled figures with help tips; wraps to two columns on
 * phones.
 *
 *   <app-figure-grid label="Risk" [figures]="risk()" />
 */
@Component({
  selector: 'app-figure-grid',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [HelpTip, ValueText, TranslatePipe],
  template: `
    <dl [attr.aria-label]="label() | t">
      @for (f of figures(); track f.label) {
        <div>
          <dt>{{ f.label | t }} <app-help-tip [term]="f.help ?? f.label" /></dt>
          <dd class="num" [class]="f.tone ?? ''" [class.na]="f.value === na">
            <app-value [text]="f.value" />
          </dd>
        </div>
      }
    </dl>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    dl {
      margin: 0;
      display: grid;
      gap: var(--space-2);
      grid-template-columns: repeat(2, minmax(0, 1fr));
      @include bp.from-tablet {
        grid-template-columns: repeat(auto-fill, minmax(9.5rem, 1fr));
      }
    }
    div {
      display: grid;
      align-content: start;
      gap: 2px;
      min-width: 0;
      padding: var(--space-2) var(--space-3);
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    dt {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    dd {
      margin: 0;
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    dd.gain {
      color: var(--up);
    }
    dd.loss {
      color: var(--down);
    }
    dd.na {
      color: var(--muted);
      font-weight: var(--weight-regular);
    }
  `,
})
export class FigureGrid {
  readonly label = input.required<string>();
  readonly figures = input.required<readonly Figure[]>();
  protected readonly na = NA;
}
