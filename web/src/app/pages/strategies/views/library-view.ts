import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  output,
  resource,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type { LibraryEntry, LibraryView as Library, TrackRecord } from '../../../api/models';
import { StrategiesService } from '../../../api/strategies.service';
import { StudioService } from '../../../api/studio.service';
import { SessionService } from '../../../core/auth/session.service';
import { formatDate } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ToastService } from '../../../core/notify/toast.service';
import { UpdatedAgo, autoRefresh } from '../../../shared/auto-refresh';
import { STATUS_WORDS } from '../../../shared/governance-labels';
import { testLabel } from '../../../shared/lab-results/survival-tests';
import { keepLoaded } from '../../../shared/ui/data-table/keep-latest';
import { PermissionNote } from '../../../shared/ui/permission-note';
import { RefreshNote } from '../../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { assetClassWords } from '../../lab/lab-requests';
import { ALPHA_FAMILY_LABELS } from '../strategy-format';

type Level = LibraryEntry['level'];
type Rhythm = NonNullable<LibraryEntry['rhythm']>;
type Author = LibraryEntry['author'];

/** The ladder, best first, with what each rung means (REQ-LEAD-LIB-2). */
export const LEVELS: readonly { id: Level; label: string; means: string }[] = [
  {
    id: 'paper',
    label: msg('Held up on paper'),
    means: msg(
      'Its paper result stayed within what its test suggested, for the days the approval check asks.',
    ),
  },
  {
    id: 'lockbox',
    label: msg('Held up in its lockbox'),
    means: msg('The months kept back from every test looked about the same as the ones before.'),
  },
  {
    id: 'robust',
    label: msg('Passed the robustness tests'),
    means: msg('It passed every robustness test of the approval check, with trading costs.'),
  },
  {
    id: 'tested',
    label: msg('Tested on past years'),
    means: msg('It was tested on past prices. A robustness test failed or is still missing.'),
  },
  { id: 'idea', label: msg('Idea only'), means: msg('No test of it is on record yet.') },
];

const RHYTHMS: Readonly<Record<Rhythm, string>> = {
  intraday: msg('During the day'),
  daily: msg('Every day'),
  weekly: msg('Every week'),
  monthly: msg('Every month'),
  quarterly: msg('Every quarter'),
  half_yearly: msg('Every half year'),
  yearly: msg('Every year'),
  once: msg('Buys once'),
};

const AUTHORS: Readonly<Record<Author, string>> = {
  you: msg('You'),
  member: msg('Another member'),
  stonks: msg('Stonks'),
  unknown: msg('Not on record'),
};

type FilterId = 'family' | 'asset' | 'rhythm' | 'author';
type Filters = Readonly<Record<FilterId, string>>;
const NO_FILTERS: Filters = { family: '', asset: '', rhythm: '', author: '' };

interface FilterField {
  id: FilterId;
  label: string;
  options: { value: string; label: string }[];
}

/** What the search looks through: the name, the tickers and the idea. */
function searchText(e: LibraryEntry): string {
  return [e.name, e.summary, e.idea, ...(e.tickers ?? [])].join(' ').toLocaleLowerCase();
}

function passes(e: LibraryEntry, f: Filters, words: readonly string[]): boolean {
  return (
    (!f.family || e.family === f.family) &&
    (!f.asset || (e.asset_classes ?? []).some((c) => c === f.asset)) &&
    (!f.rhythm || e.rhythm === f.rhythm) &&
    (!f.author || e.author === f.author) &&
    (!words.length || words.every((w) => searchText(e).includes(w)))
  );
}

/** "3 of 27 passed the robustness tests." */
export function libraryStandfirst(library: Pick<Library, 'entries'>): string {
  const all = library.entries.length;
  const passed = library.entries.filter((e) => e.level !== 'idea' && e.level !== 'tested').length;
  return passed
    ? t('{passed} of {all} passed the robustness tests.', { passed, all })
    : t('{all} strategies and ideas. None has passed the robustness tests yet.', { all });
}

/**
 * Strategies > Library: every strategy put on trial here and the built-in
 * ideas, grouped by how far each one got (REQ-LEAD-LIB-1 to -6).
 *
 * The order is the server's and there is no other: level, days on paper,
 * name. No return shows here, so nothing invites a pick by the luckiest
 * figure. One read, then the search and the filters work in the browser, as
 * on All. A strategy that fell short of its test stays and says since when.
 * Authors are You, Another member or Stonks, never a name.
 */
@Component({
  selector: 'app-library-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    PermissionNote,
    RefreshNote,
    UpdatedAgo,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  template: `
    <h2 class="visually-hidden">{{ 'Library' | t }}</h2>
    @if (!shown() && library.error()) {
      <app-error-state
        [title]="'Could not load the library' | t"
        [error]="library.error()"
        (retry)="library.reload()"
      />
    } @else if (!shown()) {
      <app-loading-state [label]="'Loading the library' | t" [rows]="6" />
    } @else {
      @if (library.error()) {
        <app-refresh-note (retry)="library.reload()" />
      }
      <p class="intro">
        {{
          'Strategies stand here by how far they were checked, never by their return. A level is no promise of a profit.'
            | t
        }}
        @if (shown()?.track_record; as r) {
          {{ recordWords(r) }}
        }
      </p>

      <div class="controls">
        <div class="search">
          <label for="library-search">{{ 'Search the library' | t }}</label>
          <input
            id="library-search"
            type="search"
            class="input"
            [placeholder]="'Name, ticker or idea' | t"
            autocomplete="off"
            spellcheck="false"
            [value]="search()"
            (input)="search.set($any($event.target).value)"
          />
        </div>
        <button
          type="button"
          class="btn more"
          aria-controls="library-filters"
          [attr.aria-expanded]="open()"
          (click)="open.set(!open())"
        >
          {{ 'Filters' | t }}
          @if (nFilters(); as n) {
            <span class="num">{{ n }}</span>
          }
        </button>
        <div id="library-filters" class="filters" [class.open]="open()">
          @for (f of fields(); track f.id) {
            <div class="field">
              <label [for]="'library-' + f.id">{{ f.label | t }}</label>
              <select
                class="input"
                [id]="'library-' + f.id"
                (change)="setFilter(f.id, $any($event.target).value)"
              >
                <option value="" [selected]="!filters()[f.id]">{{ 'All' | t }}</option>
                @for (o of f.options; track o.value) {
                  <option [value]="o.value" [selected]="filters()[f.id] === o.value">
                    {{ o.label }}
                  </option>
                }
              </select>
            </div>
          }
        </div>
      </div>

      <div class="filter-pills levels" role="group" [attr.aria-label]="'Evidence level' | t">
        <button
          type="button"
          class="filter-pill"
          [attr.aria-pressed]="level() === null"
          (click)="level.set(null)"
        >
          {{ 'All' | t }} <span class="count num">{{ matching().length }}</span>
        </button>
        @for (l of counts(); track l.id) {
          <button
            type="button"
            class="filter-pill"
            [attr.aria-pressed]="level() === l.id"
            (click)="level.set(l.id)"
          >
            {{ l.label | t }} <span class="count num">{{ l.count }}</span>
          </button>
        }
      </div>

      <div class="count-line">
        <span aria-live="polite">{{ countLabel() }}</span>
        <app-updated-ago [at]="auto.updatedAt()" />
      </div>

      @if (!canLab()) {
        <app-permission-note permission="lab.run" [action]="copyAction" />
      }

      @for (g of groups(); track g.id) {
        <section class="level" [attr.aria-labelledby]="'library-level-' + g.id">
          <header>
            <span class="steps" aria-hidden="true">
              @for (on of g.steps; track $index) {
                <i [class.on]="on"></i>
              }
            </span>
            <h3 [id]="'library-level-' + g.id">{{ g.label | t }}</h3>
            <p>{{ g.means | t }}</p>
          </header>
          <ul>
            @for (e of g.entries; track e.kind + e.id) {
              <li [class.idea]="e.kind === 'idea'">
                <div class="what">
                  <p class="name">
                    @if (e.kind === 'strategy') {
                      <a [routerLink]="['/strategies', e.id]">{{ e.name }}</a>
                    } @else {
                      <span>{{ e.name }}</span>
                    }
                    <span class="status">{{ statusWords(e) | t }}</span>
                  </p>
                  @if (e.summary) {
                    <p class="summary">{{ e.summary }}</p>
                  }
                  <p class="facts">{{ facts(e) }}</p>
                </div>
                <div class="evidence">
                  @if (e.unavailable) {
                    <p class="warn">
                      {{
                        'It could not be read, so its level says nothing. Reload the page to try again.'
                          | t
                      }}
                    </p>
                  }
                  @if (e.fell_short_on; as day) {
                    <p class="warn">
                      {{ 'Fell short of its test on {date}' | t: { date: date(day) } }}
                    </p>
                  } @else if (e.days_on_paper) {
                    <p>{{ paperWords(e.days_on_paper) }}</p>
                  }
                  @if (e.failed_tests?.length) {
                    <p>{{ 'Did not hold up: {tests}' | t: { tests: failedWords(e) } }}</p>
                  }
                  @if (twinName(e); as name) {
                    <p>{{ 'Almost the same as {name}' | t: { name } }}</p>
                  }
                  @if (newer(e); as next) {
                    <p>
                      {{ 'It has a newer version' | t }}:
                      <a [routerLink]="['/strategies', next.id]">{{ next.name }}</a>
                    </p>
                  }
                  @if (folded().get(e.id); as twins) {
                    <details>
                      <summary>{{ twinsWords(twins.length) }}</summary>
                      <ul class="twins">
                        @for (x of twins; track x.id) {
                          <li>
                            <a [routerLink]="['/strategies', x.id]">{{ x.name }}</a>
                            <span class="status">{{ levelLabel(x) | t }}</span>
                          </li>
                        }
                      </ul>
                    </details>
                  }
                </div>
                <div class="act">
                  @if (e.copying === 'private_code') {
                    <p class="private">{{ 'Its code is private' | t }}</p>
                  } @else if (canLab()) {
                    @if (e.copying === 'rules') {
                      <button
                        type="button"
                        class="btn"
                        [disabled]="copying() !== null"
                        [attr.aria-busy]="copying() === e.id"
                        [attr.aria-label]="'Copy to my drafts: {name}' | t: { name: e.name }"
                        (click)="copy(e)"
                      >
                        {{ copying() === e.id ? ('Copying…' | t) : ('Copy to my drafts' | t) }}
                      </button>
                    } @else if (e.lab_strategy) {
                      <a
                        class="btn"
                        routerLink="/lab"
                        [queryParams]="labQuery(e)"
                        [attr.aria-label]="'Test in the lab: {name}' | t: { name: e.name }"
                        >{{ 'Test in the lab' | t }}</a
                      >
                    }
                  }
                </div>
              </li>
            }
          </ul>
        </section>
      } @empty {
        <app-empty-state
          [title]="'Nothing matches' | t"
          [message]="'No strategy or idea has all of these. Try fewer filters.' | t"
        >
          <button type="button" class="btn" (click)="clear()">{{ 'Clear filters' | t }}</button>
        </app-empty-state>
      }
    }
  `,
  styleUrl: './library-view.scss',
})
export class LibraryView {
  private readonly api = inject(StrategiesService);
  private readonly studio = inject(StudioService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);

  /** The data-built standfirst for the page header. */
  readonly lead = output<string>();

  protected readonly canLab = computed(() => this.session.can('lab.run'));
  protected readonly copyAction = msg('Copy a strategy or test an idea');

  protected readonly library = resource({ loader: () => this.api.library() });
  protected readonly auto = autoRefresh(() => [this.library]);
  protected readonly shown = keepLoaded(this.library);

  protected readonly search = signal('');
  protected readonly filters = signal<Filters>(NO_FILTERS);
  protected readonly level = signal<Level | null>(null);
  /** Phones keep the four filters behind one button. */
  protected readonly open = signal(false);
  /** The id of the strategy being copied. */
  protected readonly copying = signal<string | null>(null);

  protected readonly nFilters = computed(
    () => Object.values(this.filters()).filter((v) => v).length,
  );
  /** What each filter offers: only values somebody in the library has. */
  protected readonly fields = computed<FilterField[]>(() => {
    const entries = this.shown()?.entries ?? [];
    const pick = (labels: Readonly<Record<string, string>>, has: (value: string) => boolean) =>
      Object.keys(labels)
        .filter(has)
        .map((value) => ({ value, label: t(labels[value]) }));
    const classes = [...new Set(entries.flatMap((e) => e.asset_classes ?? []))].sort();
    return [
      {
        id: 'family',
        label: msg('Kind of idea'),
        options: pick(ALPHA_FAMILY_LABELS, (v) => entries.some((e) => e.family === v)),
      },
      {
        id: 'asset',
        label: msg('Trades'),
        options: classes.map((c) => ({ value: c, label: assetClassWords([c]) })),
      },
      {
        id: 'rhythm',
        label: msg('Decides'),
        options: pick(RHYTHMS, (v) => entries.some((e) => e.rhythm === v)),
      },
      {
        id: 'author',
        label: msg('Made by'),
        options: pick(AUTHORS, (v) => entries.some((e) => e.author === v)),
      },
    ];
  });

  /** Entries that pass the search and the four filters, in the server's order. */
  protected readonly matching = computed(() => {
    const words = this.search().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const filters = this.filters();
    return (this.shown()?.entries ?? []).filter((e) => passes(e, filters, words));
  });
  protected readonly counts = computed(() =>
    LEVELS.map((l) => ({ ...l, count: this.matching().filter((e) => e.level === l.id).length })),
  );
  /** What the search, the filters and the picked level leave. */
  private readonly listed = computed(() =>
    this.matching().filter((e) => this.level() === null || e.level === this.level()),
  );
  /** The entries folded under each listed one they are almost the same as.
   * One whose lead is filtered out stands on its own and names it. */
  protected readonly folded = computed(() => {
    const ids = new Set(this.listed().map((e) => e.id));
    const out = new Map<string, LibraryEntry[]>();
    for (const e of this.listed()) {
      const lead = e.almost_same_as?.strategy_id;
      if (lead && ids.has(lead)) out.set(lead, [...(out.get(lead) ?? []), e]);
    }
    return out;
  });
  private readonly under = computed(
    () => new Set([...this.folded().values()].flat().map((e) => e.id)),
  );
  protected readonly groups = computed(() =>
    LEVELS.map((l, i) => ({
      ...l,
      steps: LEVELS.map((_, step) => step < LEVELS.length - i),
      entries: this.listed().filter((e) => e.level === l.id && !this.under().has(e.id)),
    })).filter((g) => g.entries.length),
  );
  protected readonly countLabel = computed(() =>
    t('{n} of {all} shown', {
      n: this.listed().length,
      all: this.shown()?.entries.length ?? 0,
    }),
  );

  constructor() {
    effect(() => {
      const library = this.shown();
      if (library) this.lead.emit(libraryStandfirst(library));
    });
  }

  protected setFilter(id: FilterId, value: string): void {
    this.filters.update((f) => ({ ...f, [id]: value }));
  }

  protected clear(): void {
    this.search.set('');
    this.filters.set(NO_FILTERS);
    this.level.set(null);
  }

  protected readonly date = formatDate;

  protected statusWords(e: LibraryEntry): string {
    if (e.kind === 'idea') return msg('Built-in idea');
    return STATUS_WORDS[e.status as keyof typeof STATUS_WORDS] ?? '';
  }

  /** "Trend, Stocks, every month, SPY.US and 3 more, by another member". */
  protected facts(e: LibraryEntry): string {
    const names = e.tickers ?? [];
    const more = (e.n_tickers ?? 0) - 3;
    const tickers = names.slice(0, 3).join(', ');
    return [
      t(ALPHA_FAMILY_LABELS[e.family ?? 'other']),
      assetClassWords(e.asset_classes ?? []),
      e.rhythm ? t(RHYTHMS[e.rhythm]) : '',
      more > 0 ? t('{names} and {n} more', { names: tickers, n: more }) : tickers,
      e.kind === 'idea' ? '' : t(AUTHORS[e.author]),
    ]
      .filter(Boolean)
      .join(' · ');
  }

  protected levelLabel(e: LibraryEntry): string {
    return LEVELS.find((l) => l.id === e.level)?.label ?? '';
  }

  /** The entry a strategy is almost the same as, by name. */
  protected twinName(e: LibraryEntry): string {
    const lead = e.almost_same_as?.strategy_id;
    return lead ? (this.shown()?.entries.find((x) => x.id === lead)?.name ?? '') : '';
  }

  /** The newest version its author linked to it (REQ-LEAD-LIB-7). */
  protected newer(e: LibraryEntry): LibraryEntry | undefined {
    const id = e.newer_version;
    return id ? this.shown()?.entries.find((x) => x.id === id) : undefined;
  }

  protected twinsWords(n: number): string {
    return n === 1 ? t('1 more is almost the same') : t('{n} more are almost the same', { n });
  }

  /** How often a test told the truth here, with no share below the floor
   * (REQ-LEAD-LIB-9). */
  protected recordWords(r: TrackRecord): string {
    if (r.shown && r.held_up !== null && r.held_up !== undefined) {
      return t(
        '{well} of {all} strategies that finished their paper period did as well as their test suggested, stopped ones counted.',
        { well: r.held_up, all: r.finished },
      );
    }
    return t(
      'How many do as well as their test suggested shows here once {min} have finished their paper period. So far: {n}.',
      { min: r.min_shown ?? 10, n: r.finished },
    );
  }

  protected paperWords(n: number): string {
    return n === 1 ? t('1 day on paper') : t('{n} days on paper', { n });
  }

  protected failedWords(e: LibraryEntry): string {
    return (e.failed_tests ?? []).map(testLabel).join(', ');
  }

  protected labQuery(e: LibraryEntry): Record<string, string | null> {
    return { strategy: e.lab_strategy ?? null, tickers: e.tickers?.join(',') || null };
  }

  /** A private draft with this strategy's rules, opened in the Studio. */
  protected async copy(e: LibraryEntry): Promise<void> {
    if (this.copying() !== null) return;
    this.copying.set(e.id);
    try {
      const draft = await this.studio.fromStrategy(e.id);
      this.toasts.success(t('Made {name}.', { name: draft.name }));
      await this.router.navigate(['/studio', draft.id]);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.copying.set(null);
    }
  }
}
