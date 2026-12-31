import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { EquityPoint } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { ChartSeries } from '../chart/chart-engine';
import { TimeSeriesChart } from '../chart/time-series-chart';
import { NA } from '../metrics';
import { HelpTip } from '../ui/help-tip';
import { ResearchOnly } from '../ui/research-only';
import { ValueText } from '../ui/value-text';
import { chartTime } from './backtest-result';
import { numOrNa, rebase } from './result-figures';
import { scoreWithTries } from './tries';

/** One of the two results side by side. */
export interface CompareSide {
  /** "Backtest 3", "Momentum, 2026-10-01 14:02". */
  name: string;
  /** Candle size, so a minute curve keeps its time of day. */
  interval: string;
  equity: readonly EquityPoint[];
  /** The benchmark over the same dates, when the result has one. */
  benchmark?: { name: string; equity: readonly EquityPoint[] } | null;
}

export interface CompareRow {
  label: string;
  a: string;
  b: string;
  /** Glossary term for the help tip; none shows when it is unknown. */
  help?: string;
}

export interface CompareGroup {
  title: string;
  rows: readonly CompareRow[];
  /** Mark the rows where the two differ (settings; figures always differ). */
  marks?: boolean;
}

/**
 * "A: Backtest 1": the name of a side wherever it shows, with the letter of
 * its picker. Two runs of one strategy in the same minute would otherwise
 * read the same on the chart and in the table (U-24).
 */
export function sideName(letter: 'A' | 'B', side: CompareSide): string {
  return `${letter}: ${side.name}`;
}

/** How many differences the line above the table names. */
const NAMED_DIFFERENCES = 6;

/** Which settings and tests differ, in one line; null without such rows. */
export function differences(groups: readonly CompareGroup[]): string | null {
  const rows = groups.filter((g) => g.marks).flatMap((g) => g.rows);
  if (!rows.length) return null;
  const labels = rows.filter((r) => r.a !== r.b).map((r) => t(r.label));
  if (!labels.length) return t('A and B have the same settings and the same test results.');
  const more = labels.length - NAMED_DIFFERENCES;
  const what = labels.slice(0, NAMED_DIFFERENCES).join(', ');
  return more > 0
    ? t('A and B differ in: {what} and {n} more.', { what, n: more })
    : t('A and B differ in: {what}.', { what });
}

/** "1.2 (12 tries)": a Sharpe ratio never stands without its try count (P2). */
export function sharpeWithTries(
  sharpe: number | null | undefined,
  tries: number | null | undefined,
): string {
  const value = numOrNa(sharpe);
  if (value === NA) return NA;
  return scoreWithTries(value, tries);
}

function sameLine(a: readonly EquityPoint[], b: readonly EquityPoint[]): boolean {
  return (
    a.length === b.length &&
    a[0]?.timestamp === b[0]?.timestamp &&
    a.at(-1)?.timestamp === b.at(-1)?.timestamp
  );
}

/** Both curves and their benchmarks, each rebased to 100. A shared benchmark is drawn once. */
export function compareSeries(a: CompareSide, b: CompareSide): ChartSeries[] {
  const line = (
    id: string,
    label: string,
    side: CompareSide,
    equity: readonly EquityPoint[],
    style: Pick<ChartSeries, 'color' | 'dashed'>,
  ): ChartSeries => {
    const values = rebase(equity);
    return {
      id,
      label,
      kind: 'line',
      format: 'number',
      ...style,
      points: equity.map((p, i) => ({
        time: chartTime(p.timestamp, side.interval),
        value: values[i],
      })),
    };
  };
  const out = [
    line('a', sideName('A', a), a, a.equity, { color: 'primary' }),
    line('b', sideName('B', b), b, b.equity, { color: 'violet' }),
  ];
  const [x, y] = [a.benchmark, b.benchmark];
  const shared = !!x && !!y && x.name === y.name && sameLine(x.equity, y.equity);
  if (x)
    out.push(
      line('bench-a', shared ? x.name : t('{name} (A)', { name: x.name }), a, x.equity, {
        color: 'muted',
      }),
    );
  if (y && !shared)
    out.push(
      line('bench-b', t('{name} (B)', { name: y.name }), b, y.equity, {
        color: 'muted',
        dashed: true,
      }),
    );
  return out.filter((s) => s.points.length > 1);
}

/**
 * Two results side by side: both equity curves with their benchmarks on one
 * chart, then rows of figures and settings with the two values next to each
 * other. The Studio compares two backtests of a draft with it and the Lab
 * two lab runs. The page turns its results into `sides` and `groups`.
 *
 *   <app-compare-results [a]="a()" [b]="b()" [groups]="groups()" [note]="note()" />
 */
@Component({
  selector: 'app-compare-results',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [HelpTip, ResearchOnly, TimeSeriesChart, TranslatePipe, ValueText],
  template: `
    <!-- LAB-UI-4: simulated research, never PAPER or LIVE and never brass. -->
    <app-research-only kind="hypothetical" />
    @if (note(); as n) {
      <p class="callout note" data-tone="warn" role="note">{{ n }}</p>
    }
    @if (series().length) {
      <app-time-series-chart
        [ariaLabel]="'Both results and their benchmarks, all rebased to 100' | t"
        [summary]="summary()"
        [series]="series()"
        [height]="280"
      />
      <p class="muted small">{{ 'Every line starts at 100.' | t }}</p>
    } @else {
      <p class="muted small">{{ 'No curves were kept for these results.' | t }}</p>
    }
    @if (differs(); as line) {
      <p class="differences">{{ line }}</p>
    }
    <table class="table compare">
      <caption class="visually-hidden">
        {{
          '{a} and {b} side by side' | t: { a: nameA(), b: nameB() }
        }}
      </caption>
      <colgroup>
        <col class="what" />
        <col />
        <col />
      </colgroup>
      <thead>
        <tr>
          <td></td>
          <th scope="col"><span class="key key-a" aria-hidden="true"></span>{{ nameA() }}</th>
          <th scope="col"><span class="key key-b" aria-hidden="true"></span>{{ nameB() }}</th>
        </tr>
      </thead>
      @for (g of groups(); track g.title) {
        <tbody>
          <tr class="group">
            <th scope="colgroup" colspan="3">{{ g.title | t }}</th>
          </tr>
          @for (r of g.rows; track r.label) {
            <tr [class.differs]="!!g.marks && r.a !== r.b">
              <th scope="row">
                {{ r.label | t }}
                @if (r.help) {
                  <app-help-tip [term]="r.help" />
                }
                @if (g.marks && r.a !== r.b) {
                  <span class="diff">{{ 'Different' | t }}</span>
                }
              </th>
              <td><app-value [text]="r.a" /></td>
              <td><app-value [text]="r.b" /></td>
            </tr>
          }
        </tbody>
      }
    </table>
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    p {
      margin: 0;
    }
    .small,
    .note {
      font-size: var(--text-sm);
    }
    .differences {
      max-width: var(--measure);
    }
    .small {
      margin-top: calc(-1 * var(--space-2));
    }
    /* Three fixed columns that wrap, so phones need no sideways scroll. */
    .compare {
      width: 100%;
      table-layout: fixed;
    }
    .what {
      width: 34%;
    }
    .compare th,
    .compare td {
      height: auto;
      padding-block: var(--space-2);
      text-align: left;
      vertical-align: top;
      white-space: normal;
      overflow-wrap: anywhere;
    }
    .compare tbody th {
      font-weight: var(--weight-regular);
      color: var(--ink-2);
    }
    .compare .group th {
      padding-top: var(--space-4);
      font-weight: var(--weight-semibold);
      color: var(--ink);
    }
    .differs td {
      font-weight: var(--weight-semibold);
    }
    .diff {
      display: block;
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .key {
      display: inline-block;
      width: 10px;
      height: 3px;
      margin-right: 6px;
      vertical-align: middle;
      border-radius: var(--radius-xs);
    }
    .key-a {
      background: var(--accent);
    }
    .key-b {
      background: var(--chart-violet);
    }
  `,
})
export class CompareResults {
  readonly a = input.required<CompareSide>();
  readonly b = input.required<CompareSide>();
  readonly groups = input.required<readonly CompareGroup[]>();
  /** Why the two are not fully comparable (other dates, other data). */
  readonly note = input<string | null>(null);

  protected readonly nameA = computed(() => sideName('A', this.a()));
  protected readonly nameB = computed(() => sideName('B', this.b()));
  protected readonly differs = computed(() => differences(this.groups()));
  protected readonly series = computed(() => compareSeries(this.a(), this.b()));
  /** The chart in words: where each line ends. */
  protected readonly summary = computed(() =>
    this.series()
      .map((s) =>
        t('{name} ends at {value}.', {
          name: s.label,
          value: formatNumber(s.points.at(-1)!.value, { digits: 1 }),
        }),
      )
      .join(' '),
  );
}

/** Said when two results do not cover the same dates. */
export const OTHER_DATES = msg(
  'These two cover different dates, so part of the difference is the market, not the rules.',
);
