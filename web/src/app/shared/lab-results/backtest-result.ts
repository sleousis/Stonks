import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { BacktestResult, FlowNext, FlowTrade } from '../../api/models';
import {
  formatDate,
  formatMoney,
  formatNumber,
  formatPercent,
  toneClass,
} from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { ChartSeries } from '../chart/chart-engine';
import { TimeSeriesChart } from '../chart/time-series-chart';
import { StatTile } from '../ui/stat-tile';
import {
  FigureGrid,
  benchmarkFigures,
  benchmarkName,
  coveredDays,
  figureNote,
  headlineFigures,
  numOrNa,
  pctOrNa,
  rebase,
  riskFigures,
  tradeFigures,
} from './result-figures';
import { BacktestCosts } from './backtest-costs';
import { EvidenceSection } from './evidence-section';
import { FillSources } from './fill-sources';
import { FlowResult } from './flow-result';
import { noTradesText } from './no-trades';
import { TestCheckNote } from './test-check-note';
import { TimeSplitLine } from './time-split-line';
import { ResearchOnly } from '../ui/research-only';
import { strategyDisplayName } from '../strategy-names';

/** Drawdown from the running peak, as a fraction (0 at a new high, negative below). */
export function drawdownSeries(values: readonly number[]): number[] {
  let peak = -Infinity;
  return values.map((v) => {
    peak = Math.max(peak, v);
    return peak > 0 ? v / peak - 1 : 0;
  });
}

/** What was converted and into what, or '' for a test in one currency. */
export function convertedText(r: Pick<BacktestResult, 'converted_from' | 'currency'>): string {
  const from = r.converted_from ?? [];
  if (!from.length || !r.currency) return '';
  return t(
    'Money is in {currency}. Shares in {others} were converted at the rate known each day.',
    {
      currency: r.currency,
      others: from.join(', '),
    },
  );
}

/** Chart time: the date for daily bars, the full timestamp for intraday bars. */
export function chartTime(timestamp: string, interval: string): string {
  const intraday = /^\d+(m|h)$/.test(interval);
  return intraday ? timestamp : timestamp.slice(0, 10);
}

/**
 * One backtest: headline tiles, the equity curve (against its benchmark,
 * both rebased to 100, when there is one) with drawdown below, then risk,
 * trade and benchmark figures. Non-finite figures read as the empty mark.
 * A rule strategy's result carries a summary and shows as `app-flow-result`.
 */
@Component({
  selector: 'app-backtest-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BacktestCosts,
    EvidenceSection,
    FillSources,
    FlowResult,
    ResearchOnly,
    TestCheckNote,
    StatTile,
    TimeSeriesChart,
    FigureGrid,
    TimeSplitLine,
    TranslatePipe,
  ],
  template: `
    @let r = result();
    @if (r.known_years; as k) {
      <!-- A trained model saw these prices, so the result proves little (REQ-FLOW-BLOCK-10). -->
      <div class="callout known-years" data-tone="warn" role="note">
        <p class="callout-title">{{ 'This model may already know these years.' | t }}</p>
        <p>
          {{
            'It learned from prices up to {day}. Test a period that starts after that day.'
              | t: { day: date(k.until) }
          }}
        </p>
      </div>
    }
    @if (r.summary; as s) {
      <p class="meta muted">
        {{ strategyName(r.strategy_id) }} · {{ '{interval} bars' | t: { interval: r.interval } }} ·
        <span class="num-text">{{ '{start} to {end}' | t: covered() }}</span>
        @if (r.data_as_of; as day) {
          ·
          <span class="num-text data-day">{{ 'Prices up to {day}.' | t: { day: date(day) } }}</span>
        }
      </p>
      @if (converted(); as note) {
        <p class="meta muted converted">{{ note }}</p>
      }
      <app-flow-result
        [summary]="s"
        [checks]="r.checks"
        [actions]="actions()"
        (act)="act.emit($event)"
        [explains]="explains()"
        (why)="why.emit($event)"
      >
        @if (noTrades(); as why) {
          <p lead>{{ why }}</p>
        }
        <div more class="stack">
          <app-evidence-section [evidence]="r.evidence" [coverage]="null" />
          @if (r.trade_stats) {
            <app-figure-grid [label]="'Trade figures' | t" [figures]="tradeStats()" />
          }
          @if (costs(); as c) {
            <app-backtest-costs [costs]="c" [currency]="r.currency" />
          }
          @if (r.benchmark && s.judged) {
            <p class="muted bench-name">
              {{ 'Against {benchmark}' | t: { benchmark: benchLabel() } }}
            </p>
            <app-figure-grid [label]="'Benchmark figures' | t" [figures]="bench()" />
          }
          @if (r.fill_sources; as f) {
            <app-fill-sources [result]="r" [sources]="f" />
          }
          <app-time-split-line [timing]="r.timing" />
        </div>
      </app-flow-result>
    } @else {
      <!-- LAB-UI-4: simulated research, never PAPER or LIVE and never brass. -->
      <app-research-only kind="hypothetical" />
      <p class="meta muted">
        {{ strategyName(r.strategy_id) }} · {{ '{interval} bars' | t: { interval: r.interval } }} ·
        <span class="num-text">{{ '{start} to {end}' | t: covered() }}</span>
        @if (r.data_as_of; as day) {
          ·
          <span class="num-text data-day">{{ 'Prices up to {day}.' | t: { day: date(day) } }}</span>
        }
      </p>
      @if (converted(); as note) {
        <p class="meta muted converted">{{ note }}</p>
      }
      @if (r.checks; as c) {
        <app-test-check-note [check]="c" />
      }
      <div class="tiles" role="group" [attr.aria-label]="'Backtest metrics' | t">
        <app-stat-tile
          class="tile-return"
          [label]="'Total return' | t"
          featured
          [value]="pct(r.final_return, true)"
          [detail]="endValue()"
          [detailTone]="tone(r.final_return)"
        />
        @for (f of headline(); track f.label) {
          <app-stat-tile [label]="f.label" [value]="f.value" [detail]="note(f)" />
        }
        @if (trades() !== null) {
          <app-stat-tile [label]="'Trades' | t" [value]="num(trades(), 0)" />
        }
      </div>

      @if (noTrades(); as why) {
        <section
          class="callout no-trades"
          data-tone="warn"
          role="status"
          aria-labelledby="bt-none-title"
        >
          <h3 id="bt-none-title" class="callout-title">{{ 'Why nothing traded' | t }}</h3>
          <p>{{ why }}</p>
        </section>
      }

      @if (r.equity.length > 1) {
        <app-time-series-chart
          [ariaLabel]="
            hasBenchmark()
              ? ('Equity against the benchmark, both rebased to 100, with drawdown below' | t)
              : ('Backtest equity, with drawdown below' | t)
          "
          [summary]="summary()"
          [series]="series()"
          [height]="300"
        />
        @if (hasBenchmark()) {
          <p class="legend muted">
            {{ 'Strategy and {benchmark} both start at 100.' | t: { benchmark: benchLabel() } }}
          </p>
        }
      } @else {
        <p class="muted none">
          {{ 'No equity curve: the window had fewer than two bars.' | t }}
        </p>
      }

      <app-evidence-section [evidence]="r.evidence" [coverage]="null" />

      <section aria-labelledby="bt-risk-title">
        <h3 id="bt-risk-title">{{ 'Risk' | t }}</h3>
        <app-figure-grid [label]="'Risk figures' | t" [figures]="risk()" />
      </section>

      <section aria-labelledby="bt-trades-title">
        <h3 id="bt-trades-title">{{ 'Trades' | t }}</h3>
        @if (r.trade_stats) {
          <app-figure-grid [label]="'Trade figures' | t" [figures]="tradeStats()" />
        } @else {
          <p class="muted none">{{ 'No trade statistics for this result.' | t }}</p>
        }
      </section>

      @if (costs(); as c) {
        <app-backtest-costs [costs]="c" [currency]="r.currency" />
      }

      @if (r.fill_sources; as f) {
        <app-fill-sources [result]="r" [sources]="f" />
      }

      <section aria-labelledby="bt-bench-title">
        <h3 id="bt-bench-title">{{ 'Against the benchmark' | t }}</h3>
        @if (r.benchmark; as b) {
          <p class="muted bench-name">
            {{ benchLabel() }} · <span class="num">{{ b.n_obs }}</span> {{ 'bars compared' | t }}
          </p>
          <app-figure-grid [label]="'Benchmark figures' | t" [figures]="bench()" />
        } @else {
          <p class="muted none">
            {{
              'No benchmark for this run. Pick one (auto, EW or a ticker) in the form to compare.'
                | t
            }}
          </p>
        }
      </section>

      @if (r.equal_weight; as ew) {
        <!-- REQ-STRAT-STUDIO-24: the universe bought equally on day one and held. -->
        <section aria-labelledby="bt-ew-title">
          <h3 id="bt-ew-title">{{ 'Against the equal-weight universe' | t }}</h3>
          <p class="muted bench-name">
            {{ ewLabel() }} · <span class="num">{{ ew.n_obs }}</span> {{ 'bars compared' | t }}
          </p>
          <app-figure-grid [label]="'Equal-weight figures' | t" [figures]="ewFigures()" />
        </section>
      }
      <app-time-split-line [timing]="r.timing" />
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host,
    .stack {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .meta {
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .tiles {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .tile-return {
      grid-column: 1 / -1;
    }
    @include bp.from-tablet {
      .tiles {
        grid-template-columns: repeat(4, minmax(0, 1fr));
      }
    }
    h3 {
      font-size: var(--text-md);
      margin-bottom: var(--space-2);
    }
    .none,
    .bench-name,
    .legend {
      font-size: var(--text-sm);
    }
    .bench-name {
      margin-bottom: var(--space-2);
      overflow-wrap: anywhere;
    }
    .legend {
      margin-top: calc(-1 * var(--space-2));
    }
    .no-trades p {
      font-size: var(--text-sm);
    }
  `,
})
export class BacktestResultView {
  protected readonly date = formatDate;
  readonly result = input.required<BacktestResult>();
  /** Next steps of a rule strategy's result the page can do, and the tapped one. */
  readonly actions = input<readonly FlowNext['code'][]>([]);
  readonly act = output<FlowNext['code']>();
  /** A rule strategy's trades offer "Why did it buy this?" (REQ-FLOW-TRACE-2). */
  readonly explains = input(false);
  readonly why = output<FlowTrade>();
  protected readonly strategyName = (id: string) => strategyDisplayName(id);

  protected readonly covered = computed(() => coveredDays(this.result()));

  /** The API's trade count (older results carry none). */
  protected readonly trades = computed(() => {
    const r = this.result();
    if (typeof r.trade_count === 'number') return r.trade_count;
    return r.trade_stats ? r.trade_stats.n_trades : null;
  });

  /** Why nothing traded, when nothing did (REQ-LAB-RUN-20). */
  protected readonly noTrades = computed(() => {
    const why = this.result().no_trades;
    return why ? noTradesText(why) : null;
  });

  protected readonly converted = computed(() => convertedText(this.result()));
  /** What the trades cost. A run that traded nothing paid nothing to explain. */
  protected readonly costs = computed(() => {
    const r = this.result();
    return r.no_trades ? null : (r.costs ?? null);
  });

  private readonly values = computed(() => this.result().equity.map((p) => p.value));
  /** The API's drawdown series when it sends one, else computed from equity. */
  private readonly drawdowns = computed(() => {
    const r = this.result();
    return r.drawdown?.length === r.equity.length
      ? r.drawdown.map((p) => p.value)
      : drawdownSeries(this.values());
  });

  protected readonly hasBenchmark = computed(
    () => (this.result().benchmark_equity?.length ?? 0) > 1,
  );
  protected readonly benchLabel = computed(() => {
    const b = this.result().benchmark;
    return b ? benchmarkName(b) : t('Benchmark');
  });

  protected readonly headline = computed(() => headlineFigures(this.result()));
  protected readonly note = figureNote;
  protected readonly risk = computed(() => riskFigures(this.result()));
  protected readonly tradeStats = computed(() => {
    const r = this.result();
    return r.trade_stats ? tradeFigures(r.trade_stats, r.currency) : [];
  });
  protected readonly bench = computed(() => {
    const b = this.result().benchmark;
    return b ? benchmarkFigures(b) : [];
  });

  protected readonly ewLabel = computed(() => {
    const b = this.result().equal_weight;
    return b ? benchmarkName(b) : t('Equal-weight universe');
  });
  protected readonly ewFigures = computed(() => {
    const b = this.result().equal_weight;
    return b ? benchmarkFigures(b) : [];
  });

  protected readonly endValue = computed(() => {
    const v = this.values();
    return v.length
      ? t('{start} to {end}', {
          start: formatMoney(v[0], { currency: this.result().currency }),
          end: formatMoney(v.at(-1), { currency: this.result().currency }),
        })
      : null;
  });

  protected readonly series = computed<ChartSeries[]>(() => {
    const r = this.result();
    const dd = this.drawdowns();
    const times = r.equity.map((p) => chartTime(p.timestamp, r.interval));
    const drawdown: ChartSeries = {
      id: 'drawdown',
      label: t('Drawdown'),
      kind: 'area',
      color: 'loss',
      pane: 1,
      format: 'percent',
      points: dd.map((value, i) => ({ time: times[i], value })),
    };
    if (!this.hasBenchmark()) {
      return [
        {
          id: 'equity',
          label: t('Equity'),
          kind: 'line',
          color: 'primary',
          format: 'money',
          currency: r.currency,
          points: r.equity.map((p, i) => ({ time: times[i], value: p.value })),
        },
        drawdown,
      ];
    }
    const bench = r.benchmark_equity ?? [];
    const strategy = rebase(r.equity);
    const benchmark = rebase(bench);
    return [
      {
        id: 'equity',
        label: t('Strategy'),
        kind: 'line',
        color: 'primary',
        format: 'number',
        points: strategy.map((value, i) => ({ time: times[i], value })),
      },
      {
        id: 'benchmark',
        label: this.benchLabel(),
        kind: 'line',
        color: 'muted',
        format: 'number',
        points: bench.map((p, i) => ({
          time: chartTime(p.timestamp, r.interval),
          value: benchmark[i],
        })),
      },
      drawdown,
    ];
  });

  protected readonly summary = computed(() => {
    const r = this.result();
    // A loop, not Math.min(...): a minute backtest has more points than a call takes.
    const worst = this.drawdowns().reduce((min, d) => (d < min ? d : min), 0);
    let text = t(
      'Equity from {start} to {end}: {values}, total return {total}. Worst drawdown {worst}.',
      {
        ...this.covered(),
        values: this.endValue() ?? '',
        total: formatPercent(r.final_return, { signed: true }),
        worst: formatPercent(worst),
      },
    );
    if (this.hasBenchmark()) {
      const bench = rebase(r.benchmark_equity ?? []).at(-1);
      const mine = rebase(r.equity).at(-1);
      text +=
        ' ' +
        t('Rebased to 100, the strategy ends at {mine} and {benchmark} at {bench}.', {
          mine: formatNumber(mine, { digits: 1 }),
          benchmark: this.benchLabel(),
          bench: formatNumber(bench, { digits: 1 }),
        });
    }
    return text;
  });

  protected pct(v: number | null | undefined, signed = false): string {
    return pctOrNa(v, signed);
  }

  protected num(v: number | null | undefined, digits: number): string {
    return numOrNa(v, digits);
  }

  protected tone(v: number | null) {
    return toneClass(v);
  }
}
