import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { EvidenceView, YearCoverageView, YearGradesView } from '../../api/models';
import { MISSING, formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** `[2015, 2016, 2017, 2020]` reads "2015 to 2017 and 2020". */
export function yearsText(years: readonly number[]): string {
  const spans: [number, number][] = [];
  for (const y of [...new Set(years)].sort((a, b) => a - b)) {
    const last = spans.at(-1);
    if (last && y === last[1] + 1) last[1] = y;
    else spans.push([y, y]);
  }
  const words = spans.map(([a, b]) =>
    a === b ? String(a) : t('{from} to {to}', { from: a, to: b }),
  );
  if (words.length <= 1) return words.join('');
  return t('{list} and {last}', { list: words.slice(0, -1).join(', '), last: words.at(-1)! });
}

/** The years whose values are not mostly as filed or kept at filing. */
export function badYears(rows: readonly YearGradesView[] | undefined): number[] {
  return (rows ?? []).filter((r) => !r.point_in_time).map((r) => r.year);
}

/** The grade shares of one year, largest first. */
export function gradeShares(row: YearGradesView): { grade: string; share: number }[] {
  const total = row.total || 1;
  return Object.entries(row.counts ?? {})
    .map(([grade, n]) => ({ grade, share: n / total }))
    .sort((a, b) => b.share - a.share);
}

const TABLE_LABELS: Record<string, string> = {
  income_statement: msg('income statement'),
  balance_sheet: msg('balance sheet'),
  cash_flow_statement: msg('cash flow statement'),
};

/** Per statement table, the years its delisted names trail the active ones. */
export function shortTables(
  byTable: Record<string, readonly YearCoverageView[]> | null | undefined,
): { table: string; years: number[] }[] {
  return Object.entries(byTable ?? {})
    .map(([table, rows]) => ({ table, years: rows.filter((c) => c.warn).map((c) => c.year) }))
    .filter((r) => r.years.length > 0);
}

/** One column of the year table: a kind of data and its rows by year. */
interface GradeColumn {
  label: string;
  words: Record<string, string>;
  rows: ReadonlyMap<number, YearGradesView>;
}

/** One group of the coverage table: an input and its rows by year. */
interface CoverageGroup {
  label: string | null;
  rows: ReadonlyMap<number, YearCoverageView>;
}

const byYear = <T extends { year: number }>(rows: readonly T[] | null | undefined) =>
  new Map((rows ?? []).map((r) => [r.year, r]));

const yearsOf = (columns: readonly { rows: ReadonlyMap<number, unknown> }[]): number[] =>
  [...new Set(columns.flatMap((c) => [...c.rows.keys()]))].sort((a, b) => b - a);

/** A heading starts with a capital, in either language. */
const cap = (text: string): string => text.charAt(0).toLocaleUpperCase() + text.slice(1);

const GRADE_LABELS: Record<string, string> = {
  as_filed: msg('read from the filing'),
  seen_live: msg('kept at filing'),
  loaded_later: msg('loaded later'),
  date_assumed: msg('date assumed'),
};
/** Sector labels and estimates are never filed, only kept. */
const KEPT_LABELS: Record<string, string> = { ...GRADE_LABELS, seen_live: msg('kept that year') };

/**
 * How point in time the data behind a result is (REQ-LEAD-HIST-2 to -4):
 * which years read values loaded later or with an assumed date, the years
 * in which delisted names have values less often, and the date from which
 * non-US statements were kept at filing. **Year by year** opens the tables:
 * each year's mix of statements, sector labels and estimates, and how many
 * names had a value, active and delisted apart.
 */
@Component({
  selector: 'app-evidence-section',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @let e = evidence();
    @if (hasAny()) {
      <section aria-labelledby="ts-evidence-title">
        <h3 id="ts-evidence-title">{{ 'How trustworthy the history is' | t }}</h3>
        @if (sentence(); as s) {
          <p class="callout" data-tone="warn" role="status">{{ s }}</p>
        } @else if (gradeYears().length && !e?.non_us) {
          <p class="note">{{ 'Every year reads values as they were known then.' | t }}</p>
        }
        @if (e?.non_us; as n) {
          <p class="callout" data-tone="warn">
            @if (n.first_live) {
              {{
                'Statements of non-US names are not point in time before {day}, so a result on earlier years is not clean.'
                  | t: { day: date(n.first_live) }
              }}
            } @else {
              {{ 'Statements of non-US names were never kept at filing, so no year is clean.' | t }}
            }
          </p>
        }
        @if (tables().length) {
          @for (s of tables(); track s.table) {
            <p class="note">
              {{
                'In {years} delisted names have a {input} less often than active ones, so names that later failed are missing.'
                  | t: { years: years(s.years), input: tableLabel(s.table) }
              }}
            </p>
          }
        } @else if (shortYears().length) {
          <p class="note">
            {{
              'In {years} delisted names have a value less often than active ones, so names that later failed are missing.'
                | t: { years: years(shortYears()) }
            }}
          </p>
        }
        @if (gradeYears().length || coverageYears().length) {
          <details>
            <summary>
              <span class="disclosure-chev" aria-hidden="true"></span>{{ 'Year by year' | t }}
            </summary>
            @if (gradeYears().length) {
              <div
                class="table-scroll"
                tabindex="0"
                role="region"
                [attr.aria-label]="'What was known, per year' | t"
              >
                <table class="table" data-part="grades">
                  <thead>
                    <tr>
                      <th scope="col">{{ 'Year' | t }}</th>
                      @for (c of gradeColumns(); track c.label) {
                        <th scope="col">{{ c.label | t }}</th>
                      }
                    </tr>
                  </thead>
                  <tbody>
                    @for (y of gradeYears(); track y) {
                      <tr>
                        <th scope="row" class="num">{{ y }}</th>
                        @for (c of gradeColumns(); track c.label) {
                          <td>
                            @for (g of shares(c, y); track g.grade) {
                              <span class="grade"
                                >{{ g.label }} <span class="num">{{ g.share }}</span></span
                              >
                            } @empty {
                              <span class="muted">{{ 'No value' | t }}</span>
                            }
                          </td>
                        }
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
            @if (coverageYears().length) {
              <div
                class="table-scroll"
                tabindex="0"
                role="region"
                [attr.aria-label]="'Names with a value, per year' | t"
              >
                <table class="table" data-part="coverage">
                  <thead>
                    <tr>
                      <th scope="col">{{ 'Year' | t }}</th>
                      @for (g of coverageGroups(); track g.label) {
                        <th scope="col" class="end">{{ activeHeading(g) }}</th>
                        <th scope="col" class="end">{{ delistedHeading(g) }}</th>
                      }
                    </tr>
                  </thead>
                  <tbody>
                    @for (y of coverageYears(); track y) {
                      <tr>
                        <th scope="row" class="num">{{ y }}</th>
                        @for (g of coverageGroups(); track g.label) {
                          @let c = g.rows.get(y);
                          <td class="end num-text">
                            {{ part(c?.active_with_value, c?.active) }}
                          </td>
                          <td class="end num-text" [class.short]="c?.warn">
                            {{ part(c?.delisted_with_value, c?.delisted) }}
                          </td>
                        }
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
          </details>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    section {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    h3 {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .note,
    .callout {
      margin: 0;
      font-size: var(--text-sm);
      max-width: 70ch;
    }
    details {
      min-width: 0;
    }
    summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 44px;
      cursor: pointer;
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .table-scroll + .table-scroll {
      margin-top: var(--space-4);
    }
    tbody th.num {
      height: var(--row-h);
      text-align: left;
      color: var(--ink-2);
      font-size: var(--mono-scale);
    }
    .grade + .grade {
      margin-left: var(--space-3);
    }
    .short {
      color: var(--warn);
    }
  `,
})
export class EvidenceSection {
  readonly evidence = input<EvidenceView | null | undefined>(null);
  readonly coverage = input<readonly YearCoverageView[] | null | undefined>(null);

  protected readonly shortYears = computed(() =>
    (this.coverage() ?? this.evidence()?.coverage ?? []).filter((c) => c.warn).map((c) => c.year),
  );

  /** Per statement table read, the years with too few delisted values. */
  protected readonly tables = computed(() => shortTables(this.evidence()?.by_table));

  /** The kinds of data read, each with its grades by year. */
  protected readonly gradeColumns = computed<GradeColumn[]>(() => {
    const e = this.evidence();
    return [
      { label: msg('Company figures'), words: GRADE_LABELS, rows: byYear(e?.statements) },
      { label: msg('Sector labels'), words: KEPT_LABELS, rows: byYear(e?.sectors) },
      { label: msg('Analyst estimates'), words: KEPT_LABELS, rows: byYear(e?.estimates) },
    ].filter((c) => c.rows.size > 0);
  });
  protected readonly gradeYears = computed(() => yearsOf(this.gradeColumns()));

  /** Names with a value: per statement table when the result reads several,
   * else one count. */
  protected readonly coverageGroups = computed<CoverageGroup[]>(() => {
    const given = this.coverage();
    const tables = given ? [] : Object.entries(this.evidence()?.by_table ?? {});
    const groups = tables.length
      ? tables.map(([table, rows]) => ({ label: table, rows: byYear(rows) }))
      : [{ label: null, rows: byYear(given ?? this.evidence()?.coverage) }];
    return groups.filter((g) => g.rows.size > 0);
  });
  protected readonly coverageYears = computed(() => yearsOf(this.coverageGroups()));

  protected readonly hasAny = computed(() => {
    const e = this.evidence();
    return Boolean(
      e?.statements?.length ||
      e?.sectors?.length ||
      e?.estimates?.length ||
      e?.non_us ||
      this.coverageYears().length ||
      this.shortYears().length ||
      this.tables().length,
    );
  });

  /** Which years are not point in time, in the reader's language. */
  protected readonly sentence = computed(() => {
    const e = this.evidence();
    const parts: string[] = [];
    const statements = badYears(e?.statements);
    const sectors = badYears(e?.sectors);
    if (statements.length) parts.push(t('statements in {years}', { years: yearsText(statements) }));
    if (sectors.length) parts.push(t('sector labels in {years}', { years: yearsText(sectors) }));
    if (!parts.length) return null;
    return t(
      'Not point in time: {what}. Those values were loaded later or have an assumed date, so they may hold corrections nobody knew then.',
      { what: parts.join(t(' and ')) },
    );
  });

  protected shares(
    column: GradeColumn,
    year: number,
  ): { grade: string; label: string; share: string }[] {
    const row = column.rows.get(year);
    if (!row) return [];
    return gradeShares(row).map((g) => ({
      grade: g.grade,
      label: t(column.words[g.grade] ?? g.grade),
      share: formatPercent(g.share, { digits: 0 }),
    }));
  }

  /** "82 of 100", or a dash with no such name that year. */
  protected part(withValue: number | undefined, total: number | undefined): string {
    if (!total) return MISSING;
    return t('{n} of {total}', {
      n: formatNumber(withValue ?? 0, { digits: 0 }),
      total: formatNumber(total, { digits: 0 }),
    });
  }

  protected activeHeading(group: CoverageGroup): string {
    if (!group.label) return t('Active names with a value');
    return t('{input}, active names', { input: cap(this.tableLabel(group.label)) });
  }

  protected delistedHeading(group: CoverageGroup): string {
    if (!group.label) return t('Delisted names with a value');
    return t('{input}, delisted names', { input: cap(this.tableLabel(group.label)) });
  }

  protected tableLabel(table: string): string {
    return t(TABLE_LABELS[table] ?? table);
  }

  protected years(list: readonly number[]): string {
    return yearsText(list);
  }

  protected date(d: string): string {
    return formatDate(d);
  }
}
