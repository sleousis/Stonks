import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { RankTestView } from '../../../api/models';
import { formatDate, formatMoney, formatNumber } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { pctOrNa } from '../../../shared/lab-results/result-figures';
import { DataTable, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { ResearchOnly } from '../../../shared/ui/research-only';
import { StatTile } from '../../../shared/ui/stat-tile';
import {
  type BucketRow,
  type RankReading,
  barLayout,
  bucketRows,
  periodOf,
  reading,
} from './rank-test-requests';

const READING: Record<RankReading, string> = {
  both: msg('The names it puts first beat the whole list in both halves of the window.'),
  one: msg(
    'The names it puts first beat the whole list in only one half of the window. That can be luck.',
  ),
  none: msg('The names it puts first did not beat the whole list in either half of the window.'),
  unknown: msg('There is too little data to compare both halves of the window.'),
};

/**
 * A rank test's outcome: one sentence, the yearly return of each group as
 * bars, then every figure as a table. All after costs.
 */
@Component({
  selector: 'app-rank-test-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DataTable, ResearchOnly, StatTile, TranslatePipe],
  template: `
    @let r = result();
    <app-research-only kind="hypothetical" />
    @if (r.status !== 'ok') {
      <p class="callout note" data-tone="neutral" role="status">
        {{ 'Not enough data for a rank test. Add names or widen the window.' | t }}
        {{ r.note }}
      </p>
    } @else {
      <p class="reading" role="status">{{ words() | t }}</p>
      <div class="tiles tile-grid">
        <app-stat-tile
          [label]="'Names it puts first, a year' | t"
          featured
          [help]="false"
          [value]="pct(best()?.yearly_return)"
          [detail]="'After costs' | t"
        />
        <app-stat-tile
          [label]="'All the names, a year' | t"
          [help]="false"
          [value]="pct(all()?.yearly_return)"
          [detail]="'Equal parts, after costs' | t"
        />
        <app-stat-tile
          [label]="'First less last group' | t"
          [help]="false"
          [value]="pct(r.spread?.['whole'])"
          [detail]="'A year' | t"
        />
        <app-stat-tile
          [label]="'Names swapped a year' | t"
          [help]="false"
          [value]="turnover()"
          [detail]="'Share of the first group' | t"
        />
      </div>

      <section aria-labelledby="rt-bars-title">
        <h3 id="rt-bars-title">{{ 'Yearly return of each group' | t }}</h3>
        <p class="small">
          {{
            'Group 1 holds the names with the best scores. A ranking that works steps down from group 1.'
              | t
          }}
        </p>
        <table class="bars">
          <caption class="visually-hidden">
            {{
              'Yearly return of each group' | t
            }}
          </caption>
          <tbody>
            @for (b of bars(); track b.place) {
              <tr>
                <th scope="row">{{ 'Group {n}' | t: { n: b.place } }}</th>
                <td>
                  <span class="track" aria-hidden="true">
                    <span
                      class="bar"
                      [class.neg]="(b.value ?? 0) < 0"
                      [style.width.%]="b.width"
                      [style.margin-left.%]="b.offset"
                    ></span>
                  </span>
                  <span class="num value">{{ pct(b.value) }}</span>
                </td>
              </tr>
            }
          </tbody>
        </table>
      </section>

      <section aria-labelledby="rt-table-title">
        <h3 id="rt-table-title">{{ 'Against the whole list, by half' | t }}</h3>
        <app-data-table
          urlKey="halves"
          [caption]="'Against the whole list, by half' | t"
          [rows]="rows()"
          [columns]="columns"
          [rowKey]="key"
          [pageSize]="0"
          [hoist]="false"
          filter="off"
          density="compact"
        />
      </section>

      <ul class="notes">
        @if (capacity(); as c) {
          <li>{{ c }}</li>
        }
        @if (r.lockbox_start; as day) {
          <li>
            {{
              'The window ends before {date}. Later days are kept for the last test.'
                | t: { date: date(day) }
            }}
          </li>
        }
        @if (tries(); as text) {
          <li>{{ text }}</li>
        }
      </ul>
    }
  `,
  styles: `
    :host,
    section {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    :host {
      gap: var(--space-5);
    }
    h3 {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .reading {
      max-width: var(--measure);
      margin: 0;
      font-size: var(--text-lg);
      font-weight: var(--weight-medium);
    }
    .note,
    .small {
      margin: 0;
    }
    .small,
    .notes {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .notes {
      display: grid;
      gap: var(--space-1);
      max-width: var(--measure);
      margin: 0;
      padding-left: var(--space-5);
    }
    .bars {
      width: 100%;
      border-collapse: collapse;
      th {
        width: 6.5rem;
        padding: var(--space-1) var(--space-2) var(--space-1) 0;
        color: var(--ink-2);
        font-size: var(--text-sm);
        font-weight: var(--weight-regular);
        text-align: left;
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
      flex: 1 1 auto;
      height: 14px;
      overflow: hidden;
      border-radius: var(--r-tag);
      background: var(--sunk);
    }
    .bar {
      display: block;
      height: 100%;
      background: var(--up);
      &.neg {
        background: var(--down);
      }
    }
    .value {
      flex: 0 0 5.5rem;
      text-align: right;
    }
  `,
})
export class RankTestResultView {
  readonly result = input.required<RankTestView>();

  protected readonly words = computed(() => READING[reading(this.result())]);
  protected readonly rows = computed(() => bucketRows(this.result()));
  protected readonly best = computed(() => this.rows()[0]?.whole ?? null);
  protected readonly all = computed(() => periodOf(this.result().universe, 'whole'));
  protected readonly turnover = computed(() => {
    const v = this.best()?.turnover;
    return v == null ? pctOrNa(null) : `${formatNumber(v, { digits: 1 })}x`;
  });
  protected readonly bars = computed(() => {
    const values = this.rows().map((r) => r.whole?.yearly_return ?? null);
    const layout = barLayout(values);
    return this.rows().map((r, i) => ({ place: r.place, value: values[i], ...layout[i] }));
  });
  protected readonly capacity = computed(() => {
    const c = this.result().capacity;
    return c?.doubling_cash == null
      ? null
      : t('Its costs double once about {money} is invested in the first group.', {
          money: formatMoney(c.doubling_cash, { currency: c.currency, digits: 0 }),
        });
  });
  /** Each look at the same years makes a lucky result more likely (P2). */
  protected readonly tries = computed(() => {
    const n = this.result().trials;
    if (n == null) return null;
    return n === 1
      ? t('This is the first rank test of this ranking. Every test is counted.')
      : t(
          'Rank tests of this ranking and its copies so far: {n}. Each try makes a lucky result more likely.',
          { n: formatNumber(n, { digits: 0 }) },
        );
  });

  protected readonly date = formatDate;
  protected readonly pct = (v: number | null | undefined) => pctOrNa(v, true);
  protected readonly key = (r: BucketRow) => String(r.place);
  protected readonly columns: TableColumn<BucketRow>[] = [
    {
      key: 'place',
      label: msg('Group'),
      mobile: 'title',
      help: false,
      value: (r) => r.place,
      display: (r) => t('Group {n}', { n: r.place }),
    },
    {
      key: 'whole',
      label: msg('Whole window'),
      format: 'signedPercent',
      mobile: 'figure',
      tone: true,
      help: false,
      value: (r) => r.whole?.excess_universe,
    },
    {
      key: 'first',
      label: msg('First half'),
      format: 'signedPercent',
      tone: true,
      help: false,
      mobile: 'show',
      value: (r) => r.first?.excess_universe,
    },
    {
      key: 'second',
      label: msg('Second half'),
      format: 'signedPercent',
      tone: true,
      help: false,
      mobile: 'show',
      value: (r) => r.second?.excess_universe,
    },
    {
      key: 'costs',
      label: msg('Costs a year'),
      format: 'percent',
      help: false,
      value: (r) => r.whole?.costs,
    },
    {
      key: 'names',
      label: msg('Names held'),
      format: 'number',
      digits: 0,
      help: false,
      value: (r) => r.whole?.names,
    },
  ];
}
