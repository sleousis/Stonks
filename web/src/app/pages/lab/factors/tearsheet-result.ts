import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type {
  FactorTearSheetView,
  GroupIcView,
  HorizonSummaryView,
  MonthlyIcView,
} from '../../../api/models';
import { formatNumber } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import type { ChartSeries } from '../../../shared/chart/chart-engine';
import { TimeSeriesChart } from '../../../shared/chart/time-series-chart';
import { numOrNa, pctOrNa } from '../../../shared/lab-results/result-figures';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { ResearchOnly } from '../../../shared/ui/research-only';
import { StatTile } from '../../../shared/ui/stat-tile';
import { directionText, divergingColor, maxMagnitude } from './factor-requests';
import { ValueText } from '../../../shared/ui/value-text';
import { EvidenceSection } from '../../../shared/lab-results/evidence-section';
import { tiedText } from '../../../shared/lab-results/tied-text';

export const MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
] as const;

const GROUP_TITLES: Record<string, string> = {
  sector: msg('By sector'),
  asset_class: msg('By asset class'),
  size: msg('By size'),
};

/** "1 bar", "21 bars". */
export function barsText(n: number): string {
  const count = formatNumber(n, { digits: 0 });
  return n === 1 ? t('{n} bar', { n: count }) : t('{n} bars', { n: count });
}

/** Bucket labels, lowest values first: "Q1 (lowest)" .. "Q5 (highest)". */
export function bucketLabel(i: number, n: number): string {
  if (i === 0) return t('Q1 (lowest)');
  if (i === n - 1) return t('Q{n} (highest)', { n });
  return `Q${i + 1}`;
}

/** One curve of the cumulative chart, told in figures. */
export interface CurveRow {
  label: string;
  end: number | null;
  low: number | null;
  high: number | null;
}

function curveRow(label: string, values: readonly (number | null)[]): CurveRow {
  const known = values.filter((v): v is number => v != null && Number.isFinite(v));
  return {
    label,
    end: known.at(-1) ?? null,
    low: known.length ? Math.min(...known) : null,
    high: known.length ? Math.max(...known) : null,
  };
}

/** Colours of the bucket curves: bottom loss, top gain, the rest muted. */
function bucketColor(i: number, n: number): ChartSeries['color'] {
  if (i === 0) return 'loss';
  if (i === n - 1) return 'gain';
  return 'muted';
}

/**
 * A factor tear sheet: tiles, IC per horizon, the mean return of each
 * bucket as bars, the buckets' cumulative returns, IC by group, a monthly
 * IC heatmap and the long-short book's alpha and beta.
 *
 *   <app-factor-tearsheet-result [result]="view" />
 */
@Component({
  selector: 'app-factor-tearsheet-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    ValueText,
    DataTable,
    TableCell,
    StatTile,
    TimeSeriesChart,
    TranslatePipe,
    ResearchOnly,
    EvidenceSection,
  ],
  template: `
    @let r = result();
    <app-research-only kind="simulated" />
    <div class="tiles tile-grid">
      <app-stat-tile
        [label]="'Mean IC' | t"
        featured
        [help]="false"
        [value]="ic(main()?.mean_ic)"
        [detail]="r.ic_horizon ? ('Next {bars}' | t: { bars: bars(r.ic_horizon) }) : null"
      />
      <app-stat-tile label="t-stat" [help]="false" [value]="num(main()?.t_stat_hac)" />
      <app-stat-tile [label]="'Names' | t" [value]="count(r.n_tickers)" [detail]="coverageText()" />
      <app-stat-tile
        [label]="'Dates' | t"
        [value]="count(r.n_dates)"
        [detail]="'Every {bars}' | t: { bars: bars(r.every_bars) }"
      />
      <app-stat-tile
        [label]="'Alpha a year' | t"
        [help]="false"
        [value]="pct(r.alpha_beta?.alpha_annual, true)"
      />
      <app-stat-tile label="Beta" [value]="num(r.alpha_beta?.beta)" />
      @if (r.spread_after_costs; as net) {
        <app-stat-tile
          [label]="'After costs a year' | t"
          [help]="false"
          [value]="pct(net.net_annual, true)"
          [detail]="'Best minus worst bucket' | t"
        />
      }
    </div>
    <p class="explain prose">
      {{ directionLine() }}
      {{
        'Values are raw, so a factor where lower is better shows a negative IC when it works. A t-stat above 2 is unlikely to be luck.'
          | t
      }}
    </p>
    @if (r.status !== 'ok') {
      <p class="note callout" data-tone="neutral" role="status">
        {{ 'Not enough data for a tear sheet.' | t }}{{ r.note ? ' ' + r.note : '' }}
      </p>
    }

    @if (horizons().length) {
      <section aria-labelledby="ts-ic-title">
        <h3 id="ts-ic-title">{{ 'IC per horizon' | t }}</h3>
        <app-data-table
          [caption]="'IC per horizon' | t"
          [rows]="horizons()"
          [columns]="horizonColumns"
          [rowKey]="horizonKey"
          [pageSize]="0"
        >
          <ng-template appCell="horizon" [appCellOf]="horizons()" let-h>
            <span class="num">{{ bars(h.horizon) }}</span>
          </ng-template>
          <ng-template appCell="mean_ic" [appCellOf]="horizons()" let-h>
            <span class="num" [class.na]="na(h.mean_ic)"><app-value [text]="ic(h.mean_ic)" /></span>
          </ng-template>
          <ng-template appCell="icir" [appCellOf]="horizons()" let-h>
            <span class="num" [class.na]="na(h.icir)"><app-value [text]="num(h.icir)" /></span>
          </ng-template>
          <ng-template appCell="hit_rate" [appCellOf]="horizons()" let-h>
            <span class="num" [class.na]="na(h.hit_rate)"
              ><app-value [text]="pct(h.hit_rate)"
            /></span>
          </ng-template>
          <ng-template appCell="t_stat_hac" [appCellOf]="horizons()" let-h>
            <span class="num" [class.na]="na(h.t_stat_hac)"
              ><app-value [text]="num(h.t_stat_hac)"
            /></span>
          </ng-template>
          <ng-template appCell="spread_mean" [appCellOf]="horizons()" let-h>
            <span class="num" [class.na]="na(h.spread_mean)"
              ><app-value [text]="pct(h.spread_mean, true)"
            /></span>
          </ng-template>
        </app-data-table>
      </section>
    }

    @if (buckets().length) {
      <section aria-labelledby="ts-q-title">
        <h3 id="ts-q-title">{{ 'Return per bucket' | t }}</h3>
        <p class="muted small">
          {{
            'Mean return over the next {bars} of each bucket, lowest values first.'
              | t: { bars: bars(r.ic_horizon ?? 1) }
          }}
        </p>
        <figure class="bars" aria-labelledby="ts-q-title">
          <table class="bar-table">
            <caption class="sr-only">
              {{
                'Mean forward return per bucket' | t
              }}
            </caption>
            <tbody>
              @for (b of buckets(); track b.label) {
                <tr>
                  <th scope="row">{{ b.label }}</th>
                  <td>
                    <span class="track" aria-hidden="true">
                      <span
                        class="bar"
                        [class.neg]="b.value !== null && b.value < 0"
                        [style.width.%]="b.width"
                        [style.margin-left.%]="b.offset"
                      ></span>
                    </span>
                    <span class="num value" [class.na]="b.value === null">{{
                      pct(b.value, true)
                    }}</span>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </figure>
        @if (tied(); as text) {
          <p class="tied small prose">{{ text }}</p>
        }
      </section>
    }

    @if (r.spread_after_costs; as net) {
      <section aria-labelledby="ts-costs-title">
        <h3 id="ts-costs-title">{{ 'After costs' | t }}</h3>
        <p class="muted small prose">
          {{
            'The book that buys the best bucket and sells the worst, held {bars} at a time. Each time it swaps {long} of the names it buys and {short} of the names it sells, at {cost} a trade in spread and fees. The first three figures are the average of one hold. The price move from large orders is left out.'
              | t
                : {
                    bars: bars(net.period_bars),
                    long: pct(net.long_turnover),
                    short: pct(net.short_turnover),
                    cost: bps(net.one_way_bps),
                  }
          }}
        </p>
        <dl class="facts">
          <div>
            <dt>{{ 'Before costs' | t }}</dt>
            <dd class="num"><app-value [text]="pct(net.gross_mean, true)" /></dd>
          </div>
          <div>
            <dt>{{ 'Costs' | t }}</dt>
            <dd class="num"><app-value [text]="pct(negate(net.costs_mean), true)" /></dd>
          </div>
          <div>
            <dt>{{ 'After costs' | t }}</dt>
            <dd class="num"><app-value [text]="pct(net.net_mean, true)" /></dd>
          </div>
          <div>
            <dt>{{ 'After costs a year' | t }}</dt>
            <dd class="num"><app-value [text]="pct(net.net_annual, true)" /></dd>
          </div>
          <div>
            <dt>{{ 'After costs t-stat' | t }}</dt>
            <dd class="num"><app-value [text]="num(net.net_t)" /></dd>
          </div>
        </dl>
      </section>
    }

    @if (curves().length) {
      <section aria-labelledby="ts-curves-title">
        <h3 id="ts-curves-title">{{ 'Cumulative return per bucket' | t }}</h3>
        <app-time-series-chart
          [ariaLabel]="'Cumulative return of each bucket and of top minus bottom' | t"
          [summary]="curveSummary()"
          [series]="curves()"
          [height]="280"
        />
        <p class="muted small legend">
          <span class="swatch gain"></span> {{ 'Top bucket' | t }}
          <span class="swatch loss dashed"></span> {{ 'Bottom bucket' | t }}
          <span class="swatch primary"></span> {{ 'Top minus bottom' | t }}
          <span class="swatch muted"></span>
          {{ 'Buckets in between' | t }}
        </p>
        <details class="as-table">
          <summary>
            <span class="disclosure-chev" aria-hidden="true"></span
            >{{ 'Show the curves as a table' | t }}
          </summary>
          <app-data-table
            [caption]="'Cumulative return per bucket' | t"
            [rows]="curveRows()"
            [columns]="curveColumns"
            [rowKey]="curveKey"
            [pageSize]="0"
          >
            <ng-template appCell="end" [appCellOf]="curveRows()" let-row>
              <span class="num"><app-value [text]="pct(row.end, true)" /></span>
            </ng-template>
            <ng-template appCell="low" [appCellOf]="curveRows()" let-row>
              <span class="num"><app-value [text]="pct(row.low, true)" /></span>
            </ng-template>
            <ng-template appCell="high" [appCellOf]="curveRows()" let-row>
              <span class="num"><app-value [text]="pct(row.high, true)" /></span>
            </ng-template>
          </app-data-table>
        </details>
      </section>
    }

    @if (groups().length) {
      <section aria-labelledby="ts-groups-title">
        <h3 id="ts-groups-title">{{ 'IC by group' | t }}</h3>
        <p class="muted small">
          {{
            r.size_basis === 'market_cap'
              ? ('Does it work everywhere, or only in one corner? Sectors are the ones known on each date. Asset classes are today’s labels. Size is market cap.'
                | t)
              : ('Does it work everywhere, or only in one corner? Sectors are the ones known on each date. Asset classes are today’s labels. Size is dollar volume.'
                | t)
          }}
        </p>
        <div class="groups">
          @for (g of groups(); track g.key) {
            <app-data-table
              [caption]="g.title | t"
              [rows]="g.rows"
              [columns]="groupColumns"
              [rowKey]="groupKey"
              [pageSize]="0"
            >
              <ng-template appCell="mean_ic" [appCellOf]="g.rows" let-row>
                <span class="num" [class.na]="na(row.mean_ic)"
                  ><app-value [text]="ic(row.mean_ic)"
                /></span>
              </ng-template>
              <ng-template appCell="t_stat_hac" [appCellOf]="g.rows" let-row>
                <span class="num" [class.na]="na(row.t_stat_hac)"
                  ><app-value [text]="num(row.t_stat_hac)"
                /></span>
              </ng-template>
            </app-data-table>
          }
        </div>
      </section>
    }

    @if (monthly().length) {
      <section aria-labelledby="ts-monthly-title">
        <h3 id="ts-monthly-title">{{ 'Monthly IC' | t }}</h3>
        <p class="muted small">
          {{
            'Is the edge steady, or a few good months? Each cell shows the IC of its month. Green cells are above 0 and red cells below.'
              | t
          }}
        </p>
        <div
          class="scroll"
          tabindex="0"
          role="region"
          [attr.aria-label]="'Monthly IC, scrolls sideways' | t"
        >
          <table class="heat">
            <caption class="sr-only">
              {{
                'Mean IC per month' | t
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ 'Year' | t }}</th>
                @for (m of months; track m) {
                  <th scope="col">{{ m | t }}</th>
                }
              </tr>
            </thead>
            <tbody>
              @for (row of monthly(); track row.year) {
                <tr>
                  <th scope="row" class="num">{{ row.year }}</th>
                  @for (v of row.months; track $index) {
                    <td class="num" [class.na]="na(v)" [style.background]="heat(v)">
                      {{ na(v) ? '' : ic(v) }}
                    </td>
                  }
                </tr>
              }
            </tbody>
          </table>
        </div>
      </section>
    }

    @if (r.alpha_beta; as ab) {
      <section aria-labelledby="ts-alpha-title">
        <h3 id="ts-alpha-title">{{ 'Alpha and beta' | t }}</h3>
        <p class="muted small">
          {{
            ab.benchmark
              ? ('The long-short book against {benchmark}.' | t: { benchmark: ab.benchmark })
              : ('The long-short book against the equal-weight universe.' | t)
          }}
        </p>
        <dl class="facts">
          <div>
            <dt>{{ 'Alpha a year' | t }}</dt>
            <dd class="num"><app-value [text]="pct(ab.alpha_annual, true)" /></dd>
          </div>
          <div>
            <dt>{{ 'Alpha t-stat' | t }}</dt>
            <dd class="num"><app-value [text]="num(ab.alpha_t)" /></dd>
          </div>
          <div>
            <dt>{{ 'Beta' | t }}</dt>
            <dd class="num"><app-value [text]="num(ab.beta)" /></dd>
          </div>
          <div>
            <dt>{{ 'R squared' | t }}</dt>
            <dd class="num"><app-value [text]="num(ab.r_squared)" /></dd>
          </div>
          <div>
            <dt>{{ 'Periods' | t }}</dt>
            <dd class="num">{{ count(ab.n_periods ?? 0) }}</dd>
          </div>
          <div>
            <dt>{{ 'Turnover of the ranking' | t }}</dt>
            <dd class="num"><app-value [text]="pct(r.score_turnover)" /></dd>
          </div>
          <div>
            <dt>{{ 'Turnover of the top bucket' | t }}</dt>
            <dd class="num"><app-value [text]="pct(r.top_quantile_turnover)" /></dd>
          </div>
        </dl>
      </section>
    }
    <app-evidence-section [evidence]="r.evidence" [coverage]="r.coverage_by_year" />
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-5, var(--space-4));
      min-width: 0;
    }
    section {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    /* Section titles: 13px semibold, second ink. */
    h3 {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .explain,
    .note,
    .small {
      margin: 0;
    }
    .small {
      font-size: var(--text-sm);
    }
    .na {
      color: var(--muted);
    }
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip: rect(0 0 0 0);
      white-space: nowrap;
    }
    .bars {
      margin: 0;
    }
    .bar-table {
      width: 100%;
      border-collapse: collapse;
      th {
        width: 7.5rem;
        padding: var(--space-1) var(--space-2) var(--space-1) 0;
        text-align: left;
        font-weight: var(--weight-regular);
        font-size: var(--text-sm);
        color: var(--ink-2);
        white-space: nowrap;
      }
      td {
        display: flex;
        align-items: center;
        gap: var(--space-2);
        padding: var(--space-1) 0;
      }
    }
    .track {
      position: relative;
      flex: 1 1 auto;
      height: 14px;
      border-radius: var(--r-ctl);
      background: var(--sunk);
      overflow: hidden;
    }
    .bar {
      display: block;
      height: 100%;
      background: var(--up);
    }
    .bar.neg {
      background: var(--down);
    }
    .value {
      flex: 0 0 5rem;
      text-align: right;
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
    }
    .swatch {
      display: inline-block;
      width: 12px;
      height: 3px;
      border-radius: var(--r-tag);
      &.gain {
        background: var(--up);
      }
      &.loss {
        background: var(--down);
      }
      &.primary {
        background: var(--accent);
      }
      &.muted {
        background: var(--muted);
      }
      &.dashed {
        background: repeating-linear-gradient(90deg, var(--down) 0 4px, transparent 4px 6px);
      }
    }
    .as-table {
      font-size: var(--text-sm);
      color: var(--ink-2);
      summary {
        cursor: pointer;
        min-height: 32px;
        display: flex;
        align-items: center;
        gap: var(--space-2);
        @include bp.coarse {
          min-height: var(--touch-min);
        }
        @include bp.phone {
          min-height: var(--touch-min);
        }
      }
      app-data-table {
        margin-top: var(--space-2);
      }
    }
    .groups {
      display: grid;
      gap: var(--space-4);
      @include bp.from-desktop {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    .scroll {
      overflow-x: auto;
      max-width: 100%;
    }
    .heat {
      border-collapse: separate;
      border-spacing: 2px;
      font-size: var(--text-xs);
      th {
        padding: var(--space-1);
        font-weight: var(--weight-medium);
        color: var(--ink-2);
      }
      td {
        min-width: 3rem;
        padding: var(--space-1);
        text-align: center;
        border-radius: var(--r-ctl);
        background: var(--sunk);
      }
    }
    .facts {
      display: grid;
      gap: var(--space-2) var(--space-4);
      grid-template-columns: repeat(auto-fill, minmax(min(100%, 9rem), 1fr));
      margin: 0;
      dt {
        font-size: var(--text-xs);
        color: var(--muted);
      }
      dd {
        margin: 0;
        font-weight: var(--weight-medium);
      }
    }
  `,
})
export class FactorTearsheetResult {
  readonly result = input.required<FactorTearSheetView>();

  protected readonly months = MONTHS;

  protected readonly horizons = computed(() =>
    [...(this.result().horizons ?? [])].sort((a, b) => a.horizon - b.horizon),
  );
  /** The horizon the rest of the sheet uses (21 bars when asked for). */
  protected readonly main = computed(() => {
    const h = this.result().ic_horizon;
    return this.horizons().find((x) => x.horizon === h) ?? this.horizons().at(-1) ?? null;
  });

  protected readonly coverageText = computed(() => {
    const c = this.result().coverage;
    return c == null ? null : t('{pct} with a value', { pct: pctOrNa(c) });
  });

  protected readonly directionLine = computed(() => {
    const f = this.result().factor;
    return `${f.id}: ${directionText(f.direction).toLowerCase()}.`;
  });

  /** Said under the buckets when names share them. */
  protected readonly tied = computed(() => tiedText(this.result()));

  /** One bar per bucket, drawn from a zero line so negative bars go left. */
  protected readonly buckets = computed(() => {
    const means = this.main()?.quantile_means ?? [];
    const scale = maxMagnitude(means);
    const hasNeg = means.some((v) => v != null && v < 0);
    const zero = hasNeg ? 50 : 0;
    const span = hasNeg ? 50 : 100;
    return means.map((v, i) => {
      const share = v == null || scale === 0 ? 0 : (Math.abs(v) / scale) * span;
      return {
        label: bucketLabel(i, means.length),
        value: v ?? null,
        width: share,
        offset: v != null && v < 0 ? zero - share : zero,
      };
    });
  });

  protected readonly curves = computed<ChartSeries[]>(() => {
    const q = this.result().quantile_curves;
    const dates = q?.dates ?? [];
    if (!q || dates.length === 0) return [];
    const points = (values: readonly (number | null)[]) =>
      dates
        .map((time, i) => ({ time, value: values[i] }))
        .filter((p): p is { time: string; value: number } => p.value != null);
    const n = q.series?.length ?? 0;
    const series: ChartSeries[] = (q.series ?? []).map((values, i) => ({
      id: `q${i + 1}`,
      label: bucketLabel(i, n),
      kind: 'line',
      color: bucketColor(i, n),
      // Dashed, so the bottom bucket is not told from the top one by colour alone.
      dashed: n > 1 && i === 0,
      format: 'percent',
      points: points(values),
    }));
    if (q.spread?.length) {
      series.push({
        id: 'spread',
        label: t('Top minus bottom'),
        kind: 'line',
        color: 'primary',
        format: 'percent',
        points: points(q.spread),
      });
    }
    return series;
  });

  /** Each curve's end, lowest and highest point: the chart as words (WCAG 1.1.1). */
  protected readonly curveRows = computed<CurveRow[]>(() => {
    const q = this.result().quantile_curves;
    const n = q?.series?.length ?? 0;
    const rows = (q?.series ?? []).map((values, i) => curveRow(bucketLabel(i, n), values));
    if (q?.spread?.length) rows.push(curveRow(t('Top minus bottom'), q.spread));
    return rows;
  });

  protected readonly curveSummary = computed(() => {
    const curves = this.result().quantile_curves;
    const end = (values?: readonly (number | null)[]) =>
      pctOrNa(values?.filter((v) => v != null).at(-1) ?? null, true);
    const buckets = curves?.series ?? [];
    const ends = t('The top bucket ended the window at {top}, the bottom one at {bottom}.', {
      top: end(buckets.at(-1)),
      bottom: end(buckets[0]),
    });
    const spread = curves?.spread ?? [];
    return spread.at(-1) == null
      ? ends
      : `${ends} ${t('Top minus bottom ended the window at {pct}.', { pct: end(spread) })}`;
  });

  protected readonly groups = computed(() =>
    Object.entries(this.result().ic_by_group ?? {})
      .filter(([, rows]) => rows.length > 0)
      .map(([key, rows]) => ({ key, title: GROUP_TITLES[key] ?? key, rows })),
  );

  protected readonly monthly = computed<MonthlyIcView[]>(() =>
    [...(this.result().monthly_ic ?? [])].sort((a, b) => a.year - b.year),
  );
  private readonly monthlyScale = computed(() =>
    maxMagnitude(this.monthly().flatMap((r) => r.months)),
  );

  protected readonly horizonKey = (h: HorizonSummaryView) => String(h.horizon);
  protected readonly curveKey = (c: CurveRow) => c.label;

  protected readonly curveColumns: TableColumn<CurveRow>[] = [
    { key: 'label', label: msg('Curve'), mobile: 'title', help: false },
    { key: 'end', label: msg('Ended at'), align: 'end', help: false },
    { key: 'low', label: msg('Lowest point'), align: 'end', help: false },
    { key: 'high', label: msg('Highest point'), align: 'end', help: false },
  ];
  protected readonly groupKey = (g: GroupIcView) => g.group;

  protected readonly horizonColumns: TableColumn<HorizonSummaryView>[] = [
    { key: 'horizon', label: msg('Next'), mobile: 'title', help: false },
    { key: 'mean_ic', label: msg('Mean IC'), align: 'end', help: false },
    { key: 'icir', label: 'ICIR', align: 'end', help: false },
    { key: 'hit_rate', label: msg('Dates with IC above 0'), align: 'end', help: false },
    { key: 't_stat_hac', label: 't-stat', align: 'end', help: false },
    { key: 'spread_mean', label: msg('Top minus bottom'), align: 'end', help: false },
  ];

  protected readonly groupColumns: TableColumn<GroupIcView>[] = [
    { key: 'group', label: msg('Group'), mobile: 'title', help: false },
    { key: 'mean_ic', label: msg('Mean IC'), align: 'end', help: false },
    { key: 't_stat_hac', label: 't-stat', align: 'end', help: false },
    { key: 'n_dates', label: msg('Dates'), format: 'number', help: false },
    {
      key: 'mean_names',
      label: msg('Names a date'),
      format: 'number',
      mobile: 'hide',
      help: false,
    },
  ];

  protected heat(v: number | null | undefined): string | null {
    return divergingColor(v, this.monthlyScale());
  }

  protected na(v: number | null | undefined): boolean {
    return typeof v !== 'number' || !Number.isFinite(v);
  }

  protected ic(v: number | null | undefined): string {
    return numOrNa(v, 3);
  }

  protected num(v: number | null | undefined): string {
    return numOrNa(v, 2);
  }

  protected pct(v: number | null | undefined, signed = false): string {
    return pctOrNa(v, signed);
  }

  protected bps(v: number | null | undefined): string {
    return this.na(v) ? numOrNa(v) : t('{n} bps', { n: numOrNa(v, 1) });
  }

  protected negate(v: number | null | undefined): number | null {
    return typeof v === 'number' ? -v : null;
  }

  protected count(n: number): string {
    return formatNumber(n, { digits: 0 });
  }

  protected bars(n: number): string {
    return barsText(n);
  }
}
