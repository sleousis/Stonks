import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  inject,
  input,
  linkedSignal,
  resource,
  type Signal,
  signal,
} from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { FactorsService } from '../../../api/factors.service';
import type { FactorView } from '../../../api/models';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { keepLatest } from '../../../shared/ui/data-table/keep-latest';
import { PageHeader } from '../../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { DataPlanNote } from '../../../shared/ui/data-plan-note';
import { LabNav } from '../lab-nav';
import {
  FORMULA_ROUTE,
  RESEARCH_SETS,
  directionText,
  factorName,
  familyName,
  historyText,
  matchesQuery,
} from './factor-requests';

type Kind = 'expression' | 'fundamental';

const COLUMNS: readonly TableColumn<FactorView>[] = [
  // The human name leads; the id waits in the row detail (F59).
  { key: 'id', label: 'Factor', mobile: 'title', value: (f) => factorName(f), help: false },
  {
    key: 'family',
    label: 'Family',
    value: (f) => familyName(f.family),
    mobile: 'inline',
    help: false,
  },
  {
    key: 'direction',
    label: 'Better when',
    value: (f) => directionText(f.direction).replace(' is better', ''),
    mobile: 'hide',
    help: false,
  },
  {
    key: 'lookback_bars',
    label: 'Needs',
    // Sorts by the bars it needs; reads as history in plain words.
    value: (f) => f.lookback_bars,
    display: (f) => historyText(f.lookback_bars),
    align: 'start',
    mobile: 'hide',
    help: false,
  },
  // The raw id, for formulas and the CLI: only in the row detail (F59).
  { key: 'factor_id', label: 'ID', value: (f) => f.id, priority: 3, group: 'For formulas' },
];

/** True while the media query matches; follows resizes and rotations. */
function mediaSignal(query: string): Signal<boolean> {
  const list = typeof matchMedia === 'function' ? matchMedia(query) : null;
  const matches = signal(list?.matches ?? false);
  if (list) {
    const onChange = (e: MediaQueryListEvent) => matches.set(e.matches);
    list.addEventListener('change', onChange);
    inject(DestroyRef).onDestroy(() => list.removeEventListener('change', onChange));
  }
  return matches.asReadonly();
}

/**
 * The factor library: every factor Stonks can compute, searchable and
 * filtered by set, family and kind. Open one for its values, a tear sheet
 * and a lab run, or write a formula of your own.
 */
@Component({
  selector: 'app-factors-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DataPlanNote,
    RouterLink,
    PageHeader,
    LabNav,
    DataTable,
    TableCell,
    EmptyState,
    ErrorState,
    LoadingState,
  ],
  template: `
    <app-page-header
      title="Lab"
      description="Factors rank names by a number per day. Test one before any strategy trades it."
    >
      <a actions class="btn" [routerLink]="['/lab/factors', formulaRoute]">Write a formula</a>
    </app-page-header>
    <app-lab-nav />
    <app-data-plan-note kind="fundamentals" />

    <section class="panel" aria-labelledby="factors-title">
      <div class="panel-head">
        <h2 id="factors-title">
          Factor library
          @if (lastCatalog()) {
            <span class="count"
              >{{
                shown().length === visibleCount()
                  ? visibleCount()
                  : shown().length + ' of ' + visibleCount()
              }}
              <span class="visually-hidden">factors</span></span
            >
          }
        </h2>
      </div>
      <div class="panel-body">
        <p class="lead">
          A factor is a number per name per day that should rank the returns that follow. Each one
          says whether higher or lower is better and how much history it needs first.
        </p>
        <button
          type="button"
          class="btn btn-compact filters-toggle"
          aria-controls="factor-more-filters"
          [attr.aria-expanded]="filtersOpen()"
          (click)="filtersOpen.set(!filtersOpen())"
        >
          {{ filtersOpen() ? 'Hide filters' : 'Filters' }}
          @if (filterCount()) {
            <span class="num">({{ filterCount() }})</span>
          }
        </button>
        <form
          class="filters"
          id="factor-more-filters"
          [class.open]="filtersOpen()"
          role="search"
          aria-label="Filter the factor library"
          (submit)="$event.preventDefault()"
        >
          <div class="field search-field">
            <label for="factor-search">Search</label>
            <input
              id="factor-search"
              class="input"
              type="search"
              autocomplete="off"
              placeholder="Momentum, volatility, Piotroski"
              [value]="query()"
              (input)="query.set($any($event.target).value)"
            />
          </div>
          <div class="field">
            <label for="factor-set">Set</label>
            <select
              id="factor-set"
              class="input"
              (change)="setFilter('set', $any($event.target).value)"
            >
              <option value="" [selected]="!set()">All sets</option>
              @for (s of sets(); track s.name) {
                <option [value]="s.name" [selected]="s.name === set()">
                  {{ s.name }} ({{ s.count }})
                </option>
              }
            </select>
          </div>
          <div class="field">
            <label for="factor-family">Family</label>
            <select
              id="factor-family"
              class="input"
              (change)="setFilter('family', $any($event.target).value)"
            >
              <option value="" [selected]="!family()">All families</option>
              @for (f of families(); track f) {
                <option [value]="f" [selected]="f === family()">{{ f }}</option>
              }
            </select>
          </div>
          <div class="field">
            <label for="factor-kind">Kind</label>
            <select
              id="factor-kind"
              class="input"
              (change)="setFilter('kind', $any($event.target).value)"
            >
              <option value="" [selected]="!kind()">Any kind</option>
              <option value="expression" [selected]="kind() === 'expression'">
                Price and volume formula
              </option>
              <option value="fundamental" [selected]="kind() === 'fundamental'">
                Fundamentals score
              </option>
            </select>
          </div>
          <label class="check research">
            <input
              type="checkbox"
              [checked]="showResearch()"
              (change)="showResearch.set($any($event.target).checked)"
            />
            Show research sets
          </label>
        </form>

        @if (catalog.error(); as err) {
          <app-error-state
            title="Could not load the factor library"
            [error]="err"
            (retry)="catalog.reload()"
          />
        } @else if (!lastCatalog()) {
          <app-loading-state label="Loading the factor library" [rows]="8" />
        } @else if (shown().length === 0) {
          <app-empty-state
            title="No factor matches"
            message="Clear the search or pick another set, family or kind. You can also write a formula of your own."
          />
        } @else {
          <app-data-table
            caption="Factors in the library"
            [rows]="shown()"
            [columns]="columns()"
            [rowKey]="key"
            [pageSize]="50"
            [busy]="catalog.isLoading()"
            density="compact"
            [filter]="'off'"
          >
            <ng-template appCell="id" [appCellOf]="shown()" let-f>
              <span class="name-cell">
                <a class="table-link cell-link" [routerLink]="['/lab/factors', f.id]">{{
                  name(f)
                }}</a>
              </span>
            </ng-template>
          </app-data-table>
        }
      </div>
    </section>
  `,
  styleUrl: '../ledger.page.scss',
  styles: `
    @use 'breakpoints' as bp;
    app-data-plan-note {
      display: block;
      margin-bottom: var(--space-6);
    }
    /* Search, set, family and kind in one row on desktop, two on tablet,
       one column on phones; the research switch sits on its own line. */
    .filters {
      display: grid;
      gap: var(--space-3) var(--space-4);
      align-items: end;
      margin-bottom: var(--space-5);
      @include bp.from-tablet {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 2fr) repeat(3, minmax(0, 1fr));
      }
      .field {
        margin: 0;
      }
    }
    /* Phones: the search shows, the set, family and kind sit behind Filters. */
    .filters-toggle {
      display: none;
    }
    @include bp.phone {
      .filters-toggle {
        display: inline-flex;
        margin-bottom: var(--space-3);
      }
      .filters:not(.open) > :not(.search-field) {
        display: none;
      }
    }
    .name-cell {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .factor-id {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .research {
      grid-column: 1 / -1;
      justify-self: start;
      min-height: var(--touch-min);
    }
    .mono {
      font-family: var(--font-mono);
      overflow-wrap: anywhere;
    }
  `,
})
export class FactorsPage {
  private readonly factors = inject(FactorsService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  /** `?set=`, `?family=` and `?kind=` narrow the list on the server. */
  readonly set = input<string>();
  readonly family = input<string>();
  readonly kind = input<string>();

  protected readonly formulaRoute = FORMULA_ROUTE;
  protected readonly query = signal('');

  protected readonly catalog = resource({
    params: () => ({
      set: this.set() || null,
      family: this.family() || null,
      kind: (this.kind() === 'expression' || this.kind() === 'fundamental'
        ? this.kind()
        : null) as Kind | null,
    }),
    loader: ({ params }) => this.factors.list(params),
  });

  /** Sets and families from the last good load, so the filters stay while one loads. */
  protected readonly lastCatalog = keepLatest(this.catalog);
  /** Research sets (alpha158) stay hidden until asked for, or picked by link. */
  protected readonly showResearch = linkedSignal(() => RESEARCH_SETS.includes(this.set() ?? ''));
  private readonly visible = computed(() =>
    (this.lastCatalog()?.factors ?? []).filter(
      (f) => this.showResearch() || !RESEARCH_SETS.includes(f.set ?? ''),
    ),
  );
  protected readonly sets = computed(() =>
    (this.lastCatalog()?.sets ?? []).filter(
      (s) => this.showResearch() || !RESEARCH_SETS.includes(s.name),
    ),
  );
  protected readonly families = computed(() => {
    const all = this.lastCatalog()?.families ?? [];
    if (this.showResearch()) return all;
    const used = new Set(this.visible().map((f) => f.family));
    return all.filter((f) => used.has(f));
  });

  protected readonly shown = computed(() =>
    this.visible().filter((f) => matchesQuery(f, this.query())),
  );
  protected readonly visibleCount = computed(() => this.visible().length);

  protected readonly key = (f: FactorView) => f.id;
  protected readonly name = factorName;
  /** Phones: the set, family and kind filters open on demand. */
  protected readonly filtersOpen = signal(false);
  protected readonly filterCount = computed(
    () => [this.set(), this.family(), this.kind()].filter(Boolean).length,
  );
  /** Tablets (768 to 1099px): the table drops Family, which the filter above carries. */
  private readonly tablet = mediaSignal('(min-width: 768px) and (max-width: 1099.98px)');
  protected readonly columns = computed(() =>
    this.tablet() ? COLUMNS.filter((c) => c.key !== 'family') : COLUMNS,
  );

  protected setFilter(name: 'set' | 'family' | 'kind', value: string): void {
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { [name]: value || null },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }
}
