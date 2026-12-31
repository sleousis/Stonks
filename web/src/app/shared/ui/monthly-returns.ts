import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { MonthlyReturn } from '../../api/models';
import { MISSING, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export const MONTHS = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
] as const; // prettier-ignore

export type MonthReturnLike = Pick<MonthlyReturn, 'month' | 'value' | 'not_final'>;
export type Tone = 'gain' | 'loss' | '';
/** How strong a cell's shade is: 1 under 2%, 2 under 5%, 3 from 5% on. */
export type Strength = 0 | 1 | 2 | 3;

export interface MonthCell {
  month: string;
  value: number | null;
  text: string;
  tone: Tone;
  strength: Strength;
}

export interface YearRow {
  year: string;
  cells: MonthCell[];
  /**
   * The months from the first to the last one with a return, for the
   * stacked phone view: never the empty months around them.
   */
  span: MonthCell[];
  /** Compounded over the months shown. */
  total: string;
  totalTone: Tone;
}

function tone(v: number | null): Tone {
  if (v === null || v === 0) return '';
  return v > 0 ? 'gain' : 'loss';
}

export function strength(v: number | null): Strength {
  if (v === null || v === 0) return 0;
  const size = Math.abs(v);
  if (size < 0.02) return 1;
  return size < 0.05 ? 2 : 3;
}

/** Monthly returns as one row per year, twelve cells each, newest year first. */
export function yearRows(months: readonly MonthReturnLike[]): YearRow[] {
  const byYear = new Map<string, Map<number, number | null>>();
  for (const m of months) {
    const [year, month] = m.month.split('-');
    if (!byYear.has(year)) byYear.set(year, new Map());
    byYear.get(year)!.set(Number(month) - 1, m.value ?? null);
  }
  return [...byYear.entries()]
    .sort(([a], [b]) => (a < b ? 1 : -1))
    .map(([year, cells]) => {
      let growth = 1;
      let any = false;
      const row = MONTHS.map((label, i) => {
        const v = cells.has(i) ? (cells.get(i) ?? null) : null;
        if (v !== null) {
          growth *= 1 + v;
          any = true;
        }
        return {
          month: label,
          value: v,
          text: v === null ? '' : formatPercent(v, { signed: true, digits: 1 }),
          tone: tone(v),
          strength: strength(v),
        };
      });
      const total = any ? growth - 1 : null;
      const first = row.findIndex((c) => c.value !== null);
      const last = row.length - 1 - [...row].reverse().findIndex((c) => c.value !== null);
      return {
        year,
        cells: row,
        span: first < 0 ? [] : row.slice(first, last + 1),
        total: total === null ? '–' : formatPercent(total, { signed: true, digits: 1 }),
        totalTone: tone(total),
      };
    });
}

/**
 * A monthly returns heatmap: one row per year, a cell per month shaded by
 * sign and size, and the year compounded at the end. Every cell carries its
 * signed percent, so the colour is never the only cue. Where the grid does
 * not fit (a phone, a narrow panel) it stacks by year instead: each year's
 * total, then only the months that have a return, so the latest month is
 * never off screen.
 *
 *   <app-monthly-returns caption="Paper return by month" [months]="sheet.monthly_returns" />
 */
@Component({
  selector: 'app-monthly-returns',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="months-scroll" tabindex="0" role="region" [attr.aria-label]="caption() | t">
      <table class="months">
        <caption class="visually-hidden">
          {{
            caption() | t
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ 'Year' | t }}</th>
            @for (m of monthNames; track m) {
              <th scope="col">{{ m | t }}</th>
            }
            <th scope="col">{{ 'Year total' | t }}</th>
          </tr>
        </thead>
        <tbody>
          @for (y of rows(); track y.year) {
            <tr>
              <th scope="row" class="num">{{ y.year }}</th>
              @for (c of y.cells; track c.month) {
                <td
                  class="num cell"
                  [class.none]="c.value === null"
                  [attr.data-tone]="c.tone"
                  [attr.data-strength]="c.strength"
                >
                  @if (c.value === null) {
                    <span aria-hidden="true">{{ missing }}</span>
                  } @else {
                    {{ c.text }}
                  }
                </td>
              }
              <td class="num total" [attr.data-tone]="y.totalTone">{{ y.total }}</td>
            </tr>
          }
        </tbody>
      </table>
    </div>
    <div class="stacked" role="region" [attr.aria-label]="caption() | t">
      @for (y of rows(); track y.year) {
        <section class="year" [attr.aria-label]="y.year">
          <p class="year-head">
            <span class="num year-name">{{ y.year }}</span>
            <span class="year-total">
              {{ 'Year total' | t }}
              <span class="num total" [attr.data-tone]="y.totalTone">{{ y.total }}</span>
            </span>
          </p>
          @if (y.span.length) {
            <dl class="year-months">
              @for (c of y.span; track c.month) {
                <div class="cell" [attr.data-tone]="c.tone" [attr.data-strength]="c.strength">
                  <dt>{{ c.month | t }}</dt>
                  <dd class="num">{{ c.text || '–' }}</dd>
                </div>
              }
            </dl>
          }
        </section>
      }
    </div>
    @if (open(); as months) {
      <p class="open" role="note">
        {{ 'Not final, cash there is not confirmed as a deposit: {months}' | t: { months } }}
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      container-type: inline-size;
    }
    .open {
      margin: var(--space-2) 0 0;
      color: var(--warn);
      font-size: var(--text-sm);
    }
    .stacked {
      display: none;
      gap: var(--space-3);
      padding: 0 var(--space-4) var(--space-3);
    }
    /* The grid needs about 44rem; narrower, it stacks by year (never hides a month). */
    @container (max-width: 46rem) {
      .months-scroll {
        display: none;
      }
      .stacked {
        display: grid;
      }
    }
    .year-head {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-1) var(--space-3);
      margin-bottom: var(--space-2);
      font-size: var(--text-sm);
    }
    .year-name {
      font-weight: var(--weight-semibold);
    }
    .year-total {
      color: var(--muted);
    }
    .year-total .total {
      padding: 0 var(--space-1);
      border-radius: var(--radius-sm);
    }
    .year-months {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(5.5rem, 1fr));
      gap: 2px;
      margin: 0;
    }
    .year-months .cell {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-2);
      padding: var(--space-2);
      border-radius: var(--radius-sm);
      background: var(--sunk);
      font-size: var(--text-sm);
    }
    .year-months dt {
      color: var(--ink-2);
    }
    .year-months dd {
      margin: 0;
    }
    .months-scroll {
      overflow-x: auto;
      padding: 0 var(--space-4) var(--space-3);
    }
    .months {
      width: 100%;
      min-width: 44rem;
      border-collapse: separate;
      border-spacing: 2px 0;
      font-size: var(--text-sm);
    }
    th {
      padding: var(--space-1) var(--space-2);
      color: var(--muted);
      font-weight: var(--weight-medium);
      text-align: right;
    }
    th[scope='row'] {
      text-align: left;
      color: var(--ink);
    }
    /* No boxes: only months with a return are tinted, a hairline between years. */
    td {
      padding: var(--space-1) var(--space-2);
      text-align: right;
      white-space: nowrap;
    }
    tbody tr + tr > * {
      border-top: 1px solid var(--rule);
    }
    td.none {
      color: var(--muted);
    }
    .cell[data-tone='gain'],
    .total[data-tone='gain'] {
      background: var(--up-soft);
      color: var(--up);
    }
    .cell[data-tone='loss'],
    .total[data-tone='loss'] {
      background: var(--down-soft);
      color: var(--down);
    }
    .cell[data-tone='gain'][data-strength='2'] {
      background: color-mix(in srgb, var(--up) 22%, var(--up-soft));
    }
    .cell[data-tone='gain'][data-strength='3'] {
      background: color-mix(in srgb, var(--up) 40%, var(--up-soft));
      color: var(--ink);
    }
    .cell[data-tone='loss'][data-strength='2'] {
      background: color-mix(in srgb, var(--down) 22%, var(--down-soft));
    }
    .cell[data-tone='loss'][data-strength='3'] {
      background: color-mix(in srgb, var(--down) 40%, var(--down-soft));
      color: var(--ink);
    }
    .total {
      font-weight: var(--weight-semibold);
    }
    @media print {
      .months-scroll {
        display: block;
        overflow: visible;
        padding: 0;
      }
      .stacked {
        display: none;
      }
      .months {
        min-width: 0;
      }
    }
  `,
})
export class MonthlyReturns {
  readonly months = input.required<readonly MonthReturnLike[]>();
  /** What the table shows, for screen readers ("Paper return by month"). */
  readonly caption = input.required<string>();

  /** The month headers, marked for the catalogue (same words as MONTHS). */
  protected readonly monthNames: readonly string[] = [
    msg('Jan'), msg('Feb'), msg('Mar'), msg('Apr'), msg('May'), msg('Jun'),
    msg('Jul'), msg('Aug'), msg('Sep'), msg('Oct'), msg('Nov'), msg('Dec'),
  ]; // prettier-ignore
  protected readonly missing = MISSING;
  protected readonly rows = computed(() => yearRows(this.months()));
  /** The months whose return can still change (REQ-LEAD-CASH-5). */
  protected readonly open = computed(() =>
    this.months()
      .filter((m) => m.not_final)
      .map((m) => `${t(MONTHS[Number(m.month.slice(5)) - 1])} ${m.month.slice(0, 4)}`)
      .join(', '),
  );
}
