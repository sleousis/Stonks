import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { EvidenceView, YearCoverageView, YearGradesView } from '../../api/models';
import { formatDate, formatPercent } from '../../core/format/format';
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

const GRADE_LABELS: Record<string, string> = {
  as_filed: msg('read from the filing'),
  seen_live: msg('kept at filing'),
  loaded_later: msg('loaded later'),
  date_assumed: msg('date assumed'),
};

/**
 * How point in time the data behind a tear sheet is (REQ-LEAD-HIST-2 to
 * -4): which years read values loaded later or with an assumed date, each
 * year's mix, the years in which delisted names have values less often,
 * and the date from which non-US statements were kept at filing.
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
        } @else {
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
        @if (e?.statements?.length) {
          <ul class="years" [attr.aria-label]="'Statement values per year' | t">
            @for (y of e!.statements; track y.year) {
              <li>
                <span class="num">{{ y.year }}</span>
                <span class="mix">{{ mix(y) }}</span>
              </li>
            }
          </ul>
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
    .years {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      gap: var(--space-1);
      font-size: var(--text-sm);
    }
    .years li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .mix {
      color: var(--muted);
      overflow-wrap: anywhere;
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

  protected readonly hasAny = computed(() => {
    const e = this.evidence();
    return Boolean(
      e?.statements?.length ||
      e?.sectors?.length ||
      e?.estimates?.length ||
      e?.non_us ||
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

  protected mix(row: YearGradesView): string {
    return gradeShares(row)
      .map((g) => `${t(GRADE_LABELS[g.grade] ?? g.grade)} ${formatPercent(g.share, { digits: 0 })}`)
      .join(', ');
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
