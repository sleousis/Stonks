import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
  linkedSignal,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { BenchNearView, BenchRowView, FactorBenchView } from '../../../../api/models';
import { formatDate, formatNumber, formatPercent } from '../../../../core/format/format';
import { msg, t } from '../../../../core/i18n/translate';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { EvidenceSection } from '../../../../shared/lab-results/evidence-section';
import { numOrNa, pctOrNa } from '../../../../shared/lab-results/result-figures';
import {
  DataTable,
  RowDetail,
  TableCell,
  type TableColumn,
} from '../../../../shared/ui/data-table/data-table';
import {
  type DetailGroup,
  type DetailItem,
  DetailGroups,
} from '../../../../shared/ui/data-table/row-detail';
import { ResearchOnly } from '../../../../shared/ui/research-only';
import { Segmented, type SegmentOption } from '../../../../shared/ui/segmented';
import { factorName } from '../factor-requests';
import { type BenchLabel, LABELS, aheadText, benchOrder, benchYears } from './bench-requests';

type Lens = 'ahead' | 'years' | 'costs';

const LENSES: readonly SegmentOption<Lens>[] = [
  { value: 'ahead', label: msg('Look-ahead') },
  { value: 'years', label: msg('Year by year') },
  { value: 'costs', label: msg('After costs') },
];

const LENS_NOTE: Readonly<Record<Lens, string>> = {
  ahead: msg(
    'The same factor against returns nearer and further away. Only one look-ahead is tested.',
  ),
  years: msg('A factor that works in most years is worth more than one good year.'),
  costs: msg(
    'What the best fifth of the names earned over the worst fifth, a year, before and after trading costs.',
  ),
};

/** One label as a filter pill: how many factors have it. */
interface LabelPill {
  label: BenchLabel | null;
  word: string;
  n: number;
}

/**
 * Many factors on the same names (REQ-UNIV-FAC-21): what worked after
 * allowing for luck, then one table with three views (look-ahead, years,
 * costs) and the factors that make the same bet.
 */
@Component({
  selector: 'app-bench-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DataTable,
    DetailGroups,
    EvidenceSection,
    ResearchOnly,
    RouterLink,
    RowDetail,
    Segmented,
    TableCell,
    TranslatePipe,
  ],
  template: `
    @let r = result();
    <app-research-only kind="hypothetical" />
    @if (r.status !== 'ok') {
      <p class="callout note" data-tone="neutral" role="status">
        {{ 'Not enough data to compare factors. Add names or widen the window.' | t }}
        {{ r.note }}
      </p>
    } @else {
      <div class="reading">
        <p class="headline" role="status">{{ headline() }}</p>
        <p class="small">{{ luck() }}</p>
      </div>

      @if (!r.run_id) {
        <p class="callout note" data-tone="warn">
          {{
            'These tries were not counted. Keep in mind that a lucky result is more likely than it looks.'
              | t
          }}
        </p>
      }

      <section aria-labelledby="fb-table-title">
        <h3 id="fb-table-title">{{ 'Score of each factor' | t }}</h3>
        <p class="small">
          {{
            'A score of 0 is no better than a guess. Above 0 the factor picked names that did better in the next {ahead}. A steady 0.03 is already good.'
              | t: { ahead: ahead(r.horizon) }
          }}
        </p>
        <div class="controls">
          <div class="filter-pills" role="group" [attr.aria-label]="'Show factors' | t">
            @for (p of pills(); track p.word) {
              <button
                type="button"
                class="filter-pill"
                [attr.aria-pressed]="p.label === picked()"
                (click)="picked.set(p.label)"
              >
                {{ p.word | t }} <span class="count">{{ count(p.n) }}</span>
              </button>
            }
          </div>
          <app-segmented
            [label]="'Show for each factor' | t"
            [options]="lenses"
            [value]="lens()"
            (valueChange)="lens.set($event)"
          />
        </div>
        <p class="small" aria-live="polite">{{ note() | t }}</p>
        <app-data-table
          [caption]="'Score of each factor' | t"
          [rows]="rows()"
          [columns]="columns()"
          [rowKey]="key"
          [rowLabel]="nameOf"
          [pageSize]="25"
          [hoist]="false"
          urlKey="scores"
          filter="off"
          density="compact"
        >
          <ng-template appCell="factor_id" [appCellOf]="rows()" let-row>
            @if (inLibrary(row)) {
              <a class="table-link cell-link" [routerLink]="['/lab/factors', row.factor_id]">{{
                nameOf(row)
              }}</a>
            } @else {
              <span class="own">{{ nameOf(row) }}</span>
            }
          </ng-template>
          <ng-template appRowDetail [appRowDetailOf]="rows()" let-row>
            @if (row.note) {
              <p class="small">
                {{ 'This factor could not be computed on these names.' | t }}
              </p>
            }
            <app-detail-groups [groups]="detail(row)" />
          </ng-template>
        </app-data-table>
      </section>

      <section aria-labelledby="fb-alike-title">
        <h3 id="fb-alike-title">{{ 'Factors that make the same bet' | t }}</h3>
        @if (groups().length) {
          <p class="small">
            {{
              'These rank the names in almost the same order. Holding two from one group is one bet, not two. 1 is exactly the same order.'
                | t
            }}
          </p>
          <ul class="groups">
            @for (g of groups(); track g.lead) {
              <li class="group">
                <p class="lead-name">{{ g.lead }}</p>
                <ul class="members">
                  @for (m of g.members; track m.id) {
                    <li>
                      <span class="member">{{ m.name }}</span>
                      <span class="num">{{ m.likeness }}</span>
                    </li>
                  }
                </ul>
              </li>
            }
          </ul>
        } @else {
          <p class="small">
            {{ 'No two of these factors rank the names in almost the same order.' | t }}
          </p>
        }
      </section>

      <ul class="notes">
        <li>
          {{
            'Names: {n}. Window: {from} to {to}.'
              | t: { n: count(r.n_tickers), from: date(r.window[0]), to: date(r.window[1]) }
          }}
          @if (r.lockbox_start; as day) {
            {{
              'The window ends before {date}. Later days are kept for the last test.'
                | t: { date: date(day) }
            }}
          }
        </li>
        @if (r.run_id) {
          <li>
            {{
              'Factors tried so far by everyone here: {n}. Each try makes a lucky result more likely.'
                | t: { n: count(r.n_trials_family ?? 0) }
            }}
          </li>
        }
        <li>{{ 'Only the tested look-ahead decides if a factor worked.' | t }}</li>
      </ul>
      <app-evidence-section [evidence]="r.evidence" />
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    /* One track that can shrink: the pills scroll inside it on a phone. */
    :host,
    section {
      grid-template-columns: minmax(0, 1fr);
    }
    :host {
      display: grid;
      gap: var(--space-6);
      min-width: 0;
    }
    section {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    h3 {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .reading {
      display: grid;
      gap: var(--space-1);
    }
    .headline {
      max-width: 60ch;
      margin: 0;
      font-size: var(--text-lg);
      font-weight: var(--weight-medium);
      text-wrap: balance;
    }
    .note,
    .small {
      margin: 0;
    }
    .small {
      max-width: 75ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .controls {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3) var(--space-5);
      min-width: 0;
      > * {
        min-width: 0;
        max-width: 100%;
      }
    }
    .own {
      overflow-wrap: anywhere;
    }
    .groups,
    .members {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .groups {
      gap: 0 var(--space-6);
      @include bp.from-desktop {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    .group {
      display: grid;
      gap: var(--space-1);
      align-content: start;
      min-width: 0;
      padding: var(--space-3) 0;
      border-top: 1px solid var(--rule);
    }
    .lead-name {
      margin: 0;
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
    .members li {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-3);
      padding: 2px 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .member {
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .notes {
      display: grid;
      gap: var(--space-1);
      max-width: 75ch;
      margin: 0;
      padding-left: var(--space-5);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class BenchResultView {
  readonly result = input.required<FactorBenchView>();
  /** Factor ids the library knows, so their names can link to their page. */
  readonly library = input<ReadonlySet<string>>(new Set());

  protected readonly lenses = LENSES;
  protected readonly lens = signal<Lens>('ahead');
  protected readonly note = computed(() => LENS_NOTE[this.lens()]);
  /** The label shown, or null for all. A new result starts on all. */
  protected readonly picked = linkedSignal<FactorBenchView, BenchLabel | null>({
    source: this.result,
    computation: () => null,
  });

  private readonly ordered = computed(() => benchOrder(this.result().rows ?? []));
  protected readonly rows = computed(() => {
    const label = this.picked();
    return label ? this.ordered().filter((r) => r.label === label) : this.ordered();
  });
  private readonly names = computed(
    () => new Map(this.ordered().map((r) => [r.factor_id, this.nameOf(r)])),
  );

  protected readonly headline = computed(() => {
    const total = this.ordered().length;
    const n = this.result().counts.alive ?? 0;
    const of = { n: this.count(n), total: this.count(total) };
    if (total === (this.result().counts.no_score ?? 0))
      return t('None of these factors could be scored on these names.');
    if (total === 1)
      return n
        ? t('This factor worked on these names.')
        : t('This factor did not work on these names.');
    if (n === 0) return t('None of these {total} factors worked on these names.', of);
    if (n === 1) return t('1 of {total} factors worked on these names.', of);
    return t('{n} of {total} factors worked on these names.', of);
  });
  protected readonly luck = computed(() =>
    t(
      'The more you compare, the more look good by luck, so the test is stricter. Up to {pct} of the ones that worked can still be luck.',
      {
        pct: formatPercent(this.result().q, { digits: 0 }),
      },
    ),
  );

  protected readonly pills = computed<LabelPill[]>(() => {
    const c = this.result().counts;
    const counts: [BenchLabel, number][] = [
      ['alive', c.alive ?? 0],
      ['reversed', c.reversed ?? 0],
      ['dead', c.dead ?? 0],
      ['n/a', c.no_score ?? 0],
    ];
    return [
      { label: null, word: msg('All'), n: this.ordered().length },
      ...counts
        .filter(([, n]) => n > 0)
        .map(([label, n]) => ({ label, word: LABELS[label].word, n })),
    ];
  });

  protected readonly groups = computed(() =>
    (this.result().groups ?? []).map((g) => ({
      lead: this.nameById(g.lead),
      members: g.members.map((m) => ({
        id: m.factor_id,
        name: this.nameById(m.factor_id),
        likeness: likenessText(m),
      })),
    })),
  );

  protected readonly columns = computed<TableColumn<BenchRowView>[]>(() => [
    {
      key: 'factor_id',
      label: msg('Factor'),
      mobile: 'title',
      wrap: true,
      help: false,
      value: (r) => this.nameOf(r),
    },
    {
      key: 'label',
      label: msg('Result'),
      format: 'status',
      mobile: 'inline',
      priority: 1,
      help: false,
      value: (r) => LABELS[r.label].rank,
      status: (r) => ({ word: t(LABELS[r.label].word), tone: LABELS[r.label].tone }),
    },
    ...this.lensColumns(),
  ]);

  private lensColumns(): TableColumn<BenchRowView>[] {
    const main = this.result().horizon;
    if (this.lens() === 'ahead')
      return (this.result().horizons ?? []).map((h) => ({
        key: `h${h}`,
        label: aheadText(h),
        sub: h === main ? t('tested') : undefined,
        mobile: h === main ? ('figure' as const) : ('show' as const),
        ...score((r) => r.horizons?.find((x) => x.horizon === h)?.score),
      }));
    const tested: TableColumn<BenchRowView> = {
      key: 'score',
      label: msg('Score'),
      mobile: 'figure',
      ...score((r) => r.score),
    };
    if (this.lens() === 'years')
      return [
        tested,
        ...benchYears(this.result().rows ?? []).map((y) => ({
          key: `y${y}`,
          label: String(y),
          mobile: 'show' as const,
          ...score((r) => r.years?.find((x) => x.year === y)?.score),
        })),
      ];
    return [
      { ...tested, mobile: 'show' },
      {
        key: 'gross',
        label: msg('Before costs'),
        mobile: 'show',
        ...yearly((r) => r.costs?.gross_annual, true),
      },
      {
        key: 'costs',
        label: msg('Costs a year'),
        mobile: 'show',
        ...yearly((r) => r.costs?.costs_annual),
      },
      {
        key: 'net',
        label: msg('After costs'),
        mobile: 'figure',
        ...yearly((r) => r.costs?.net_annual, true),
      },
    ];
  }

  /** Everything about one factor, whichever view the table shows. */
  protected detail(r: BenchRowView): DetailGroup[] {
    const groups: DetailGroup[] = [
      {
        title: msg('Look-ahead'),
        items: (r.horizons ?? []).map((h) => figure(aheadText(h.horizon), scoreText(h.score))),
      },
      {
        title: msg('Year by year'),
        items: (r.years ?? []).map((y) => figure(String(y.year), scoreText(y.score))),
      },
    ];
    const c = r.costs;
    if (c)
      groups.push({
        title: msg('Best fifth less worst fifth, a year'),
        items: [
          figure(msg('Before costs'), pctOrNa(c.gross_annual, true)),
          figure(msg('Costs a year'), pctOrNa(c.costs_annual)),
          figure(msg('After costs'), pctOrNa(c.net_annual, true)),
        ],
      });
    if (r.nearest?.length)
      groups.push({
        title: msg('Most alike'),
        items: r.nearest.map((n) => figure(this.nameById(n.factor_id), likenessText(n))),
      });
    const more: DetailItem[] = [
      { label: msg('Factor id'), text: r.factor_id },
      figure(msg('Dates'), this.count(r.n_dates)),
    ];
    if (r.post_publication_ic != null)
      more.push(figure(msg('Score since it was published'), scoreText(r.post_publication_ic)));
    groups.push({ title: msg('More'), items: more });
    return groups.filter((g) => g.items.length > 0);
  }

  private nameById(id: string): string {
    return this.names().get(id) ?? id;
  }

  protected inLibrary(r: BenchRowView): boolean {
    return this.library().has(r.factor_id);
  }

  protected readonly key = (r: BenchRowView) => r.factor_id;
  protected readonly nameOf = (r: BenchRowView) =>
    factorName({ id: r.factor_id, description: r.description ?? '', kind: r.kind as 'screen' });
  protected readonly ahead = aheadText;
  protected readonly date = formatDate;
  protected readonly count = (n: number) => formatNumber(n, { digits: 0 });
}

const figure = (label: string, text: string): DetailItem => ({ label, text, figure: true });

function scoreText(v: number | null | undefined): string {
  return v == null ? numOrNa(v) : formatNumber(v, { digits: 3, fixed: true, signed: true });
}

/** 1 is the same order, -1 the opposite one. */
function likenessText(n: BenchNearView): string {
  return formatNumber(n.likeness, { digits: 2, fixed: true });
}

/** The fields every score column shares. */
function score(value: (r: BenchRowView) => number | null | undefined) {
  return {
    format: 'score' as const,
    tone: true,
    help: false as const,
    value,
    display: (r: BenchRowView) => scoreText(value(r)),
    missing: msg('No score'),
  };
}

function yearly(value: (r: BenchRowView) => number | null | undefined, sign = false) {
  return {
    format: sign ? ('signedPercent' as const) : ('percent' as const),
    digits: 1,
    tone: sign,
    help: false as const,
    value,
    missing: msg('Too few dates'),
  };
}
