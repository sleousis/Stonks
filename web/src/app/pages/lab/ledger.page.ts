import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import { LabService } from '../../api/lab.service';
import type { LabRunRequest, LedgerRunView } from '../../api/models';
import { SystemService } from '../../api/system.service';
import { LabChoices } from '../../api/lab-choices.service';
import {
  MISSING,
  formatDate,
  formatDateTime,
  formatNumber,
  humanizeTag,
} from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { ExportButton } from '../../shared/ui/export-button';
import { PageHeader } from '../../shared/ui/page-header';
import { ResearchOnly } from '../../shared/ui/research-only';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { robustnessWords } from '../../shared/lab-results/robustness';
import { StatusPill } from '../../shared/ui/status-pill';
import { ColumnsPicker, visibleColumns } from '../../shared/ui/columns-picker';
import { LabNav } from './lab-nav';
import { strategyTitle } from './lab-requests';
import { StarterRun } from './starter-run';

/** Runs per page: the API's default page (REQ-LAB-PERF-5). */
const PAGE_SIZE = 50;

/** "stonks.strategies.examples.momentum:Momentum" -> "Momentum". */
export function className(classPath: string | null | undefined): string {
  if (!classPath) return '';
  return classPath.split(':').at(-1) ?? classPath;
}

/** A score for a table cell: 2 decimals, or the empty mark when the run has none. */
export function scoreText(score: number | null | undefined): string {
  return score == null || !Number.isFinite(score) ? MISSING : formatNumber(score, { digits: 2 });
}

/**
 * The Lab history: every lab run anyone recorded, newest first, with what
 * it set out to show and how many settings it tried. Filter by strategy,
 * open a run for the settings it tried.
 */
@Component({
  selector: 'app-ledger-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    PageHeader,
    ExportButton,
    LabNav,
    StarterRun,
    ColumnsPicker,
    DataTable,
    TableCell,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
    ResearchOnly,
  ],
  template: `
    <app-page-header [title]="'Lab' | t" [description]="standfirst()">
      @if ((page()?.total ?? 0) > 1) {
        <a actions class="btn" routerLink="/lab/ledger/compare">{{ 'Compare two runs' | t }}</a>
      }
      @if (strategy() || page()?.total) {
        <app-export-button
          actions
          kind="lab-trials"
          [label]="'All settings CSV' | t"
          [ghost]="true"
        />
      }
    </app-page-header>
    <app-lab-nav />

    <section class="page-section" aria-labelledby="ledger-title">
      <header class="section-head">
        <h2 id="ledger-title">
          {{ 'Lab history' | t }}
          @if (page(); as p) {
            <span class="count num"
              >{{ p.total }}
              <span class="visually-hidden">{{
                p.total === 1 ? ('run' | t) : ('runs' | t)
              }}</span></span
            >
          }
        </h2>
      </header>
      <div class="section-body">
        <p class="lead callout">
          {{
            'Each lab run is written down before it starts, with the idea it tests, then every setting it tries. The more settings a strategy has tried, the more likely a good result is luck, so the robustness tests count them all.'
              | t
          }}
        </p>
        <div class="toolbar">
          <form
            class="filters"
            role="search"
            [attr.aria-label]="'Filter the Lab history' | t"
            (submit)="$event.preventDefault()"
          >
            <div class="field">
              <label for="ledger-class">{{ 'Strategy' | t }}</label>
              <select
                id="ledger-class"
                class="input"
                (change)="setClass($any($event.target).value)"
              >
                <option value="" [selected]="!strategy()">{{ 'All strategies' | t }}</option>
                @for (c of classOptions(); track c.class_path) {
                  <option [value]="c.class_path" [selected]="c.class_path === strategy()">
                    {{ title(c) }}
                  </option>
                }
              </select>
            </div>
          </form>
          @if (page()?.items?.length) {
            <app-columns-picker
              [columns]="columns"
              storageKey="stonks.lab.ledger.columns"
              (hiddenChange)="hidden.set($event)"
            />
          }
        </div>

        @if (runs.error(); as err) {
          <app-error-state
            [title]="'Could not load the Lab history' | t"
            [error]="err"
            (retry)="runs.reload()"
          />
        } @else if (page(); as p) {
          @if (p.items.length === 0) {
            <app-empty-state
              [title]="strategy() ? ('No runs of this strategy yet' | t) : ('No lab runs yet' | t)"
              [message]="
                'A lab run tests a strategy on past prices, then checks the result is not luck. Nothing trades. Every run and sweep is recorded here with the settings it tries as soon as it starts.'
                  | t
              "
            >
              @if (!strategy()) {
                <!-- A first-time user starts a test from here in one tap (REQ-LAB-UI-9). -->
                <app-starter-run
                  [classes]="classOptions()"
                  [busy]="starting()"
                  (start)="startStarter($event)"
                />
              }
              <a class="btn" routerLink="/lab">{{ 'Test a strategy' | t }}</a>
            </app-empty-state>
          } @else {
            <app-research-only kind="simulated" />
            @for (k of [strategy()]; track k) {
              <app-data-table
                [caption]="'Recorded lab runs' | t"
                [rows]="p.items"
                [columns]="withSub()"
                [rowKey]="key"
                [total]="p.total"
                [offset]="p.offset"
                [busy]="runs.isLoading()"
                [pageSize]="pageSize"
                (pageChange)="offset.set($event.offset)"
              >
                <ng-template appCell="started_at" [appCellOf]="p.items" let-r>
                  <a class="cell-link num" [routerLink]="['/lab/ledger', r.id]">{{
                    when(r.started_at)
                  }}</a>
                </ng-template>
                <ng-template appCell="robustness" [appCellOf]="p.items" let-r>
                  @let w = robustness(r.robustness);
                  <span class="pills">
                    <app-status-pill [status]="w.status" [label]="w.label" />
                    @if (r.stale && r.last_verified_at) {
                      <app-status-pill
                        status="stale"
                        [label]="'Stale since {date}' | t: { date: day(r.last_verified_at) }"
                      />
                    }
                  </span>
                </ng-template>
              </app-data-table>
            }
          }
        } @else {
          <app-loading-state [label]="'Loading the Lab history' | t" [rows]="6" />
        }
      </div>
    </section>
  `,
  styleUrl: './ledger.page.scss',
})
export class LedgerPage {
  private readonly lab = inject(LabService);
  private readonly system = inject(SystemService);
  private readonly choices = inject(LabChoices);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  /** `?strategy=module:Class` narrows the list. */
  readonly strategy = input<string>();

  protected readonly pageSize = PAGE_SIZE;
  protected readonly key = (r: LedgerRunView) => r.id;
  protected readonly robustness = robustnessWords;
  protected readonly when = (iso: string) => formatDateTime(iso);
  protected readonly day = (iso: string) => formatDate(iso);

  private readonly classes = resource({ loader: () => this.system.strategyClasses() });
  protected readonly classOptions = computed(() =>
    this.classes.hasValue()
      ? [...this.classes.value()].sort((a, b) => strategyTitle(a).localeCompare(strategyTitle(b)))
      : [],
  );
  protected readonly title = strategyTitle;
  /** Class path to the catalog's plain name. */
  private readonly titles = computed(
    () => new Map(this.classOptions().map((c) => [c.class_path, strategyTitle(c)])),
  );
  /** Class path to the catalog's description, the idea a run tests when none was written. */
  private readonly ideas = computed(
    () => new Map(this.classOptions().map((c) => [c.class_path, t(c.description)])),
  );

  /** The one-tap first test is starting. */
  protected readonly starting = signal(false);

  /** Start the first test, then follow it on the Lab page (REQ-LAB-UI-9). */
  protected async startStarter(request: LabRunRequest): Promise<void> {
    this.starting.set(true);
    try {
      const job = await this.lab.startLabRun(request);
      await this.router.navigate(['/lab'], { queryParams: { job: job.id } });
    } catch {
      return; // toasted by the error interceptor
    } finally {
      this.starting.set(false);
    }
  }

  protected readonly offset = queryPage('page', PAGE_SIZE, () => this.strategy());
  protected readonly runs = resource({
    params: () => ({
      strategy_class: this.strategy() || null,
      limit: PAGE_SIZE,
      offset: this.offset(),
    }),
    loader: ({ params }) => this.lab.ledgerRuns(params),
  });
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly page = keepLatest(this.runs);

  /** Columns the viewer hid with the Columns menu. */
  protected readonly hidden = signal<string[]>([]);
  protected readonly shownColumns = computed(() => visibleColumns(this.columns, this.hidden()));
  protected readonly standfirst = computed(() => {
    const p = this.page();
    if (!p || !p.total)
      return t('Every lab run on record, the idea it tested and the settings it tried.');
    return p.total === 1
      ? t('1 lab run on record. Open one for every setting it tried.')
      : t('{n} lab runs on record. Open one for every setting it tried.', { n: p.total });
  });

  /** The objective the scores on this page are in: one label, or a mix. */
  private readonly scoreSub = computed(() => {
    const names = new Set((this.page()?.items ?? []).map((r) => r.objective).filter((o) => !!o));
    if (names.size !== 1) return t('By its objective');
    const [name] = names as Set<string>;
    return this.choices.objectiveLabel(name) ?? humanizeTag(name);
  });

  protected readonly columns: (TableColumn<LedgerRunView> & { fixed?: boolean })[] = [
    {
      key: 'started_at',
      label: msg('Started'),
      sortable: false,
      mobile: 'title',
      fixed: true,
      help: false,
    },
    {
      key: 'strategy_class',
      label: msg('Strategy'),
      sortable: false,
      wrap: true,
      value: (r) => this.titles().get(r.strategy_class ?? '') ?? className(r.strategy_class),
    },
    {
      key: 'best_score',
      label: msg('Best score'),
      format: 'score',
      sortable: false,
      mobile: 'figure',
    },
    {
      key: 'robustness',
      label: msg('Status'),
      sortable: false,
      help: 'lab_verdict',
      mobile: 'inline',
      value: (r) => robustnessWords(r.robustness).label,
    },
    {
      key: 'n_trials',
      label: msg('Settings tried'),
      format: 'integer',
      sortable: false,
      help: false,
    },
    {
      key: 'n_trials_class',
      label: msg('Settings tried in all runs'),
      format: 'integer',
      sortable: false,
      help: false,
    },
    { key: 'n_failed', label: msg('Errors'), format: 'integer', sortable: false, mobile: 'hide' },
    {
      key: 'hypothesis',
      label: msg('Idea'),
      sortable: false,
      priority: 3,
      group: msg('Idea'),
      help: false,
      value: (r) => r.hypothesis || this.ideas().get(r.strategy_class ?? '') || '',
    },
    {
      key: 'objective',
      label: msg('Scored by'),
      sortable: false,
      priority: 3,
      group: msg('Idea'),
      help: false,
      value: (r) =>
        r.objective ? (this.choices.objectiveLabel(r.objective) ?? humanizeTag(r.objective)) : null,
    },
  ];

  /** The columns with the score's objective named under its header. */
  protected readonly withSub = computed(() =>
    this.shownColumns().map((c) => (c.key === 'best_score' ? { ...c, sub: this.scoreSub() } : c)),
  );

  protected setClass(value: string): void {
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { strategy: value || null },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }
}
