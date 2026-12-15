import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { SweepResultView, SweepRowView } from '../../api/models';
import { formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { NA } from '../metrics';
import { DataTable, TableCell, type TableColumn } from '../ui/data-table/data-table';
import { StatTile } from '../ui/stat-tile';
import { humanize } from '../ui/param-form/param-spec';
import { StatusPill } from '../ui/status-pill';
import { numOrNa } from './result-figures';
import { ValueText } from '../ui/value-text';
import { ResearchOnly } from '../ui/research-only';

/** A sweep row with its place in the list (1 is best) and survival tests passed. */
export interface RankedSweepRow extends SweepRowView {
  rank: number;
  testsPassed: number;
  testsRun: number;
}

const VERDICT_ORDER: Record<SweepRowView['verdict'], number> = {
  pass: 0,
  fail: 1,
  error: 2,
  cancelled: 3,
};

function testsPassed(row: SweepRowView): [number, number] {
  const tests = Object.values(row.survival ?? {}).filter((t) => !t['not_needed']);
  return [tests.filter((t) => t['passed'] === true).length, tests.length];
}

/**
 * Best first by the server's rank, the deflated Sharpe that allows for how many strategies
 * the sweep tried (REQ-LAB-SWEEP-4). Rows with no such rank (no validation returns, or a
 * sweep from before it) follow: passed runs, then failed, errors and those a stop cut off,
 * each with the higher tuning score first and missing scores last.
 */
export function rankSweepRows(rows: readonly SweepRowView[]): RankedSweepRow[] {
  const score = (r: SweepRowView) =>
    typeof r.best_score === 'number' && Number.isFinite(r.best_score) ? r.best_score : -Infinity;
  const adjusted = (r: SweepRowView) => (typeof r.rank === 'number' ? r.rank : Infinity);
  return [...rows]
    .sort(
      (a, b) =>
        adjusted(a) - adjusted(b) ||
        VERDICT_ORDER[a.verdict] - VERDICT_ORDER[b.verdict] ||
        score(b) - score(a) ||
        a.strategy.localeCompare(b.strategy),
    )
    .map((r, i) => {
      const [passed, run] = testsPassed(r);
      return { ...r, rank: i + 1, testsPassed: passed, testsRun: run };
    });
}

/**
 * A sweep's rows: every strategy (or strategy and ticker) the lab ran,
 * ranked best first, sortable by any column.
 *
 *   <app-sweep-result [result]="view" />
 */
@Component({
  selector: 'app-sweep-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ResearchOnly, ValueText, DataTable, TableCell, StatTile, StatusPill, TranslatePipe],
  template: `
    @let r = result();
    <!-- LAB-UI-4: simulated research, never PAPER or LIVE and never brass. -->
    <app-research-only kind="hypothetical" />
    @if (r.stopped) {
      <section class="callout" aria-labelledby="sweep-stopped-title">
        <h3 id="sweep-stopped-title">{{ 'Stopped before the end' | t }}</h3>
        <p>
          {{
            'The runs that finished are below and stay in the Lab history. The rest are marked as cancelled.'
              | t
          }}
        </p>
      </section>
    }
    <div class="summary">
      <app-stat-tile [label]="'Passed' | t" [value]="count(r.passed)" detailTone="gain" />
      <app-stat-tile [label]="'Failed' | t" [value]="count(r.failed)" />
      <app-stat-tile [label]="'Errors' | t" [value]="count(r.errors)" />
      @if (r.cancelled) {
        <app-stat-tile [label]="'Cancelled' | t" [value]="count(r.cancelled)" />
      }
      <app-stat-tile
        [label]="'Basket' | t"
        [value]="count(r.universe.length)"
        [detail]="r.universe.length === 1 ? ('ticker' | t) : ('tickers' | t)"
      />
    </div>
    <p class="lead">
      {{
        'Each strategy was tuned and tested on the same data. Nothing went on trial, and every setting tried is kept in the Lab history.'
          | t
      }}
      {{
        'The more strategies you try, the more likely the best one won by luck. So the list puts first the results that still hold up after allowing for that, and shows the plain order beside it.'
          | t
      }}
      @if (r.start && r.end) {
        {{ 'Data from {start} to {end}.' | t: { start: r.start, end: r.end } }}
      }
    </p>
    @if (rows().length === 0) {
      <p class="muted">{{ 'The sweep found no strategy to run on this basket.' | t }}</p>
    } @else {
      <app-data-table
        [caption]="'Sweep results, best first' | t"
        [rows]="rows()"
        [columns]="columns"
        [rowKey]="rowKey"
        [initialSort]="{ key: 'rank', dir: 'asc' }"
        [pageSize]="25"
      >
        <ng-template appCell="strategy" [appCellOf]="rows()" let-row>
          <span class="name">{{ name(row.strategy) }}</span>
          @if (row.ticker) {
            <span class="muted ticker">{{ row.ticker }}</span>
          }
        </ng-template>
        <ng-template appCell="verdict" [appCellOf]="rows()" let-row>
          <app-status-pill [status]="row.verdict" />
          @if (row.error) {
            <span class="row-error">{{ row.error }}</span>
          }
        </ng-template>
        <ng-template appCell="adjusted_score" [appCellOf]="rows()" let-row>
          <span class="num" [class.na]="na(row.adjusted_score)"
            ><app-value [text]="chance(row.adjusted_score)" [reason]="noAdjusted(row)"
          /></span>
        </ng-template>
        <ng-template appCell="raw_rank" [appCellOf]="rows()" let-row>
          <span class="num" [class.na]="na(row.raw_rank)"
            ><app-value [text]="whole(row.raw_rank)" [reason]="noScore(row)"
          /></span>
        </ng-template>
        <ng-template appCell="best_score" [appCellOf]="rows()" let-row>
          <span class="num" [class.na]="na(row.best_score)"
            ><app-value [text]="score(row.best_score)" [reason]="noScore(row)"
          /></span>
        </ng-template>
        <ng-template appCell="tests" [appCellOf]="rows()" let-row>
          <span class="num" [class.na]="row.testsRun === 0"
            ><app-value [text]="testsText(row)"
          /></span>
        </ng-template>
      </app-data-table>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .summary {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: repeat(auto-fill, minmax(min(100%, 7.5rem), 1fr));
    }
    .callout h3,
    .callout p {
      margin: 0;
    }
    .callout h3 {
      font-size: var(--text-lead);
    }
    .lead {
      margin: 0;
      color: var(--ink-2);
    }
    .name {
      font-weight: 600;
    }
    .ticker {
      margin-left: var(--space-2);
      font-size: var(--text-xs);
    }
    .row-error {
      display: block;
      margin-top: var(--space-1);
      font-size: var(--text-xs);
      color: var(--muted);
      overflow-wrap: anywhere;
    }
    .na {
      color: var(--muted);
    }
  `,
})
export class SweepResult {
  readonly result = input.required<SweepResultView>();
  /** Strategy id to its plain name (the catalog's titles); unknown ids read in words. */
  readonly titles = input<ReadonlyMap<string, string>>(new Map());

  protected name(id: string): string {
    return this.titles().get(id) ?? humanize(id);
  }

  protected readonly rows = computed(() => rankSweepRows(this.result().rows));
  protected readonly rowKey = (r: RankedSweepRow) => `${r.strategy}|${r.ticker ?? ''}`;
  protected readonly columns: TableColumn<RankedSweepRow>[] = [
    { key: 'rank', label: msg('Rank'), format: 'number', mobile: 'hide', help: false },
    {
      key: 'strategy',
      label: msg('Strategy'),
      mobile: 'title',
      help: false,
      value: (r) => this.name(r.strategy),
    },
    {
      key: 'verdict',
      label: msg('Robustness verdict'),
      value: (r) => VERDICT_ORDER[r.verdict],
      help: 'lab_verdict',
    },
    {
      key: 'adjusted_score',
      label: msg('Chance it is not luck'),
      align: 'end',
      help: false,
    },
    { key: 'raw_rank', label: msg('Plain rank'), align: 'end', help: false },
    { key: 'best_score', label: msg('Best score'), align: 'end', help: false },
    {
      key: 'tests',
      label: msg('Tests passed'),
      value: (r) => (r.testsRun ? r.testsPassed / r.testsRun : null),
      align: 'end',
      help: false,
    },
    { key: 'n_trials', label: msg('Settings tried'), format: 'integer', help: 'trials' },
    {
      key: 'n_trials_class',
      label: msg('Settings tried in all runs'),
      format: 'integer',
      help: false,
    },
  ];

  /** Not computable: shown as the empty mark in a muted colour. */
  protected na(v: number | null | undefined): boolean {
    return typeof v !== 'number' || !Number.isFinite(v);
  }

  protected count(n: number): string {
    return formatNumber(n, { digits: 0 });
  }

  protected score(v: number | null | undefined): string {
    return numOrNa(v ?? null, 2);
  }

  /** Why a row has no score, for a screen reader; the verdict beside it shows it. */
  protected noScore(r: RankedSweepRow): string {
    if (r.verdict === 'cancelled') return msg('Not run, the sweep was stopped');
    return r.verdict === 'error'
      ? msg('The run ended with an error')
      : msg('No setting ran to a score');
  }

  /** The deflated Sharpe, a probability, as a whole percent. */
  protected chance(v: number | null | undefined): string {
    return typeof v === 'number' && Number.isFinite(v) ? formatPercent(v, { digits: 0 }) : NA;
  }

  protected whole(v: number | null | undefined): string {
    return typeof v === 'number' && Number.isFinite(v) ? formatNumber(v, { digits: 0 }) : NA;
  }

  /** Why a row has no adjusted score, for a screen reader. */
  protected noAdjusted(r: RankedSweepRow): string {
    if (r.verdict === 'cancelled') return msg('Not run, the sweep was stopped');
    return r.verdict === 'error'
      ? msg('The run ended with an error')
      : msg('Too few days of results to judge');
  }

  protected testsText(r: RankedSweepRow): string {
    return r.testsRun ? t('{n} of {total}', { n: r.testsPassed, total: r.testsRun }) : NA;
  }
}
