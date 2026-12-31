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
 * The days a test really covers. A stored history can begin after the day a
 * test asked for, and one page must not show two ranges (U-17).
 */
export function coveredDays(r: BacktestResult): { start: string; end: string } {
  return {
    start: r.equity[0]?.timestamp.slice(0, 10) ?? r.start,
    end: r.equity.at(-1)?.timestamp.slice(0, 10) ?? r.end,
  };
}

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
  /** What the figure is per or over: "per year", "per bar". */
  unit?: string;
  /** Why there is no value, shown in the unit's place when it is missing. */
  why?: string;
}

/** Shown in place of a yearly return, a Sharpe or a win rate (REQ-FLOW-HONEST-10). */
export const TOO_FEW = msg('Too few trades to judge');

const PER_YEAR = msg('per year');
const PER_BAR = msg('per bar');
const WHOLE_WINDOW = msg('whole window');
const NOTHING_TRADED = msg('Nothing traded');
const TOO_LITTLE = msg('Not enough data to work it out');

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

/**
 * Why the ratios of a backtest mean nothing, or null when they do. A value
 * that never moved has no spread to divide by: the API sends 0 for a Sharpe
 * there, which would read as a real result.
 */
export function noRatioReason(r: BacktestResult): string | null {
  if (r.no_trades) return NOTHING_TRADED;
  if (r.equity.length < 3) return TOO_LITTLE;
  const first = r.equity[0].value;
  return r.equity.every((p) => p.value === first) ? msg('The value never moved') : null;
}

/** The headline figures after the total return, each with its period or why it is missing. */
export function headlineFigures(r: BacktestResult): Figure[] {
  const none = noRatioReason(r);
  return [
    { label: 'CAGR', value: pctOrNa(r.cagr, true), unit: PER_YEAR, why: TOO_LITTLE },
    {
      label: 'Sharpe',
      value: none ? NA : numOrNa(r.sharpe),
      // A backtest runs one set of settings: no search stands behind it (P2).
      unit: msg('per year, 1 setting tried'),
      why: none ?? TOO_LITTLE,
    },
    {
      label: msg('Max drawdown'),
      value: pctOrNa(r.max_drawdown),
      unit: WHOLE_WINDOW,
      why: TOO_LITTLE,
    },
    {
      label: msg('Profit factor'),
      value: none ? NA : numOrNa(r.profit_factor),
      unit: msg('gains over losses'),
      why: none ?? msg('It had no losing bar'),
    },
  ];
}

/** Risk beyond Sharpe and max drawdown. */
export function riskFigures(r: BacktestResult): Figure[] {
  const none = noRatioReason(r);
  return [
    {
      label: 'Sortino',
      value: none ? NA : numOrNa(r.sortino),
      unit: PER_YEAR,
      why: none ?? msg('It had no losing bar'),
    },
    {
      label: 'Calmar',
      value: none ? NA : numOrNa(r.calmar),
      unit: PER_YEAR,
      why: none ?? msg('It never dropped'),
    },
    {
      label: msg('Ulcer index'),
      value: numOrNa(r.ulcer_index, 3),
      unit: WHOLE_WINDOW,
      why: TOO_LITTLE,
    },
    { label: 'VaR 95%', value: pctOrNa(r.var_95), help: 'var', unit: PER_BAR, why: TOO_LITTLE },
    {
      label: 'ES 95%',
      value: pctOrNa(r.es_95),
      help: 'expected_shortfall',
      unit: PER_BAR,
      why: TOO_LITTLE,
    },
    {
      label: msg('Longest drawdown'),
      value: barsOrNa(r.max_dd_duration_bars),
      help: 'drawdown_duration',
      unit: WHOLE_WINDOW,
      why: TOO_LITTLE,
    },
  ];
}

/** Trade-level statistics over closed round trips. */
export function tradeFigures(s: TradeStatsView, currency: string | null | undefined): Figure[] {
  const trades =
    s.n_open > 0
      ? t('{n} + {open} open', { n: formatNumber(s.n_trades, { digits: 0 }), open: s.n_open })
      : null;
  // With no closed trade an average of them is not 0, it does not exist.
  const closed = s.n_trades > 0;
  const none = closed ? TOO_LITTLE : msg('No closed trade');
  return [
    {
      label: msg('Trades'),
      value: trades ?? formatNumber(s.n_trades, { digits: 0 }),
      unit: WHOLE_WINDOW,
    },
    {
      label: msg('Win rate'),
      // The API leaves it out when the trades are too few to judge (REQ-FLOW-HONEST-10).
      value: !closed ? NA : s.win_rate === null ? t(TOO_FEW) : pctOrNa(s.win_rate, false),
      unit: msg('of closed trades'),
      why: none,
    },
    {
      label: msg('Expectancy'),
      value: closed ? moneyOrNa(s.expectancy, currency) : NA,
      tone: closed ? toneClass(s.expectancy) : '',
      unit: msg('per closed trade'),
      why: none,
    },
    // No losing trades makes the ratio unbounded; the API sends null.
    {
      label: msg('Payoff ratio'),
      value: closed ? numOrNa(s.payoff_ratio) : NA,
      unit: msg('average win over average loss'),
      why: closed ? msg('No losing trade to compare with') : none,
    },
    {
      label: msg('Avg holding time'),
      value: closed ? barsOrNa(s.avg_bars_held, 1) : NA,
      help: 'holding_time',
      unit: msg('per closed trade'),
      why: none,
    },
    {
      label: msg('Turnover'),
      value: multipleOrNa(s.turnover_annual),
      help: 'turnover',
      unit: PER_YEAR,
      why: TOO_LITTLE,
    },
    {
      label: msg('Cost drag'),
      value: pctOrNa(s.cost_drag_annual),
      help: 'cost_drag',
      unit: PER_YEAR,
      why: TOO_LITTLE,
    },
  ];
}

/** The strategy against its benchmark. */
export function benchmarkFigures(b: BenchmarkStatsView): Figure[] {
  const figures: Figure[] = [
    {
      label: msg('Excess CAGR'),
      value: pctOrNa(b.excess_cagr, true),
      tone: toneClass(b.excess_cagr),
      unit: PER_YEAR,
    },
    { label: msg('Alpha'), value: pctOrNa(b.alpha_annual, true), help: 'alpha', unit: PER_YEAR },
    { label: msg('Beta'), value: numOrNa(b.beta), unit: WHOLE_WINDOW },
    { label: msg('Information ratio'), value: numOrNa(b.information_ratio), unit: PER_YEAR },
    {
      label: msg('Up capture'),
      value: multipleOrNa(b.up_capture),
      help: 'capture_ratio',
      unit: WHOLE_WINDOW,
    },
    {
      label: msg('Down capture'),
      value: multipleOrNa(b.down_capture),
      help: 'capture_ratio',
      unit: WHOLE_WINDOW,
    },
    { label: msg('Tracking error'), value: pctOrNa(b.tracking_error), unit: PER_YEAR },
    {
      label: msg('Benchmark CAGR'),
      value: pctOrNa(b.benchmark_cagr, true),
      help: 'cagr',
      unit: PER_YEAR,
    },
  ];
  return figures.map((f) => ({ ...f, why: TOO_LITTLE }));
}

/** What stands under a figure: why it is missing, else its unit or period. */
export function figureNote(f: Figure): string | null {
  return (f.value === NA ? f.why : f.unit) ?? null;
}

/** "SPY.US", "Equal-weight universe (4 tickers)". */
export function benchmarkName(b: BenchmarkStatsView): string {
  if (b.spec.toUpperCase() === 'EW' || b.name.toUpperCase() === 'EW') {
    const n = b.members?.length ?? 0;
    if (n === 1) return t('Equal-weight universe (1 ticker)');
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
          @if (note(f); as n) {
            <dd class="note">{{ n | t }}</dd>
          }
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
    dd.note {
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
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
  protected readonly note = figureNote;
}
