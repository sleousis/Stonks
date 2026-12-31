import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { FactorsService } from '../../../../api/factors.service';
import { JobsApiService } from '../../../../api/jobs-api.service';
import type { FactorBenchRequest, FactorBenchView, Job } from '../../../../api/models';
import { UniversesService } from '../../../../api/universes.service';
import { WatchlistsService } from '../../../../api/watchlists.service';
import { SessionService } from '../../../../core/auth/session.service';
import { formatDate } from '../../../../core/format/format';
import { msg, t } from '../../../../core/i18n/translate';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { JobsService } from '../../../../core/jobs/jobs.service';
import {
  DataTable,
  TableCell,
  type TableColumn,
} from '../../../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../../../shared/ui/guarded-section';
import { JobProgress } from '../../../../shared/ui/job-progress';
import { PageHeader } from '../../../../shared/ui/page-header';
import { ErrorState, LoadingState } from '../../../../shared/ui/states';
import { JobFollower } from '../../job-follower';
import { LabNav } from '../../lab-nav';
import { BenchFormView } from './bench-form';
import { aheadText, benchTitle } from './bench-requests';
import { BenchResultView } from './bench-result';

/** How many earlier comparisons the page lists. */
const RECENT = 10;

/**
 * Compare many factors on the same names (REQ-UNIV-FAC-21). A comparison is
 * a background job, and `?job=` opens one that ran before.
 */
@Component({
  selector: 'app-factor-bench-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BenchFormView,
    BenchResultView,
    DataTable,
    ErrorState,
    GuardedSection,
    JobProgress,
    LabNav,
    LoadingState,
    PageHeader,
    RouterLink,
    TableCell,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Compare factors' | t"
      backPath="/lab/factors"
      [backLabel]="'Factor library' | t"
      [description]="
        'See which factors worked on your names, what is left after costs, and which ones only repeat each other.'
          | t
      "
    />
    <app-lab-nav />

    <section *appSection class="panel" aria-labelledby="fb-form-title">
      <div class="panel-head">
        <h2 id="fb-form-title">{{ 'What to compare' | t }}</h2>
      </div>
      <div class="panel-body">
        @if (catalog.error(); as err) {
          <app-error-state
            [title]="'Could not load the factor library' | t"
            [error]="err"
            (retry)="catalog.reload()"
          />
        } @else if (!catalog.hasValue()) {
          <app-loading-state [label]="'Loading the factor library' | t" [rows]="4" />
        } @else {
          <app-bench-form
            [sets]="catalog.value().sets"
            [universes]="universeList()"
            [universesReady]="universes.hasValue()"
            [watchlists]="watchlistList()"
            [busy]="starting()"
            (submitted)="start($event)"
          />
        }
      </div>
    </section>

    @if (run.handle(); as h) {
      <section *appSection class="panel" aria-labelledby="fb-result-title">
        <div class="panel-head">
          <h2 id="fb-result-title" tabindex="-1">{{ 'Result' | t }}</h2>
        </div>
        <div class="panel-body">
          @if (!h.done() || h.status() !== 'succeeded') {
            <app-job-progress [label]="'Factor comparison' | t" [handle]="h">
              @if (!h.done()) {
                <button
                  jobActions
                  type="button"
                  class="btn btn-ghost"
                  [disabled]="cancelling()"
                  (click)="cancel(h.jobId)"
                >
                  {{ cancelling() ? ('Cancelling…' | t) : ('Cancel' | t) }}
                </button>
              }
            </app-job-progress>
          }
          @if (run.error(); as err) {
            <app-error-state
              [title]="'Could not load the comparison' | t"
              [error]="err"
              (retry)="run.retry()"
            />
          } @else if (run.loading()) {
            <app-loading-state [label]="'Loading the comparison' | t" [rows]="8" />
          } @else if (run.result(); as r) {
            <app-bench-result [result]="r" [library]="library()" />
          }
        </div>
      </section>
    }

    @if (recent.error(); as err) {
      <app-error-state
        [title]="'Could not load your earlier comparisons' | t"
        [error]="err"
        (retry)="recent.reload()"
      />
    } @else if (earlier().length) {
      <section *appSection class="panel" aria-labelledby="fb-recent-title">
        <div class="panel-head">
          <h2 id="fb-recent-title">{{ 'Earlier comparisons' | t }}</h2>
        </div>
        <div class="panel-body">
          <app-data-table
            [caption]="'Earlier comparisons' | t"
            [rows]="earlier()"
            [columns]="columns"
            [rowKey]="key"
            [hoist]="false"
            [pageSize]="0"
            urlKey="earlier"
            filter="off"
            density="compact"
          >
            <ng-template appCell="factors" [appCellOf]="earlier()" let-row>
              <a class="table-link cell-link" [routerLink]="[]" [queryParams]="{ job: row.id }">{{
                factorsOf(row)
              }}</a>
            </ng-template>
          </app-data-table>
        </div>
      </section>
    }
  `,
  styleUrl: '../../ledger.page.scss',
  styles: `
    .panel-body {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-4);
    }
    :host > .panel + .panel,
    :host > .panel + app-error-state {
      margin-top: var(--section-gap);
    }
  `,
})
export class FactorBenchPage {
  private readonly factors = inject(FactorsService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly injector = inject(Injector);

  /** `?job=`: the comparison to show. */
  readonly job = input<string>();

  protected readonly catalog = resource({ loader: () => this.factors.list() });
  private readonly universesApi = inject(UniversesService);
  protected readonly universes = resource({ loader: () => this.universesApi.list() });
  protected readonly universeList = computed(() =>
    this.universes.hasValue() ? this.universes.value() : [],
  );
  private readonly watchlistsApi = inject(WatchlistsService);
  private readonly watchlists = resource({ loader: () => this.watchlistsApi.list() });
  protected readonly watchlistList = computed(() =>
    this.watchlists.hasValue() ? this.watchlists.value() : [],
  );
  protected readonly library = computed(
    () => new Set(this.catalog.hasValue() ? this.catalog.value().factors.map((f) => f.id) : []),
  );

  protected readonly starting = signal(false);
  protected readonly cancelling = signal(false);
  protected readonly run = new JobFollower<FactorBenchView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.factors.benchResult(id),
  );

  protected readonly recent = resource({
    params: () => (this.session.can('lab.run') ? {} : undefined),
    loader: () => this.jobsApi.list({ kind: 'factor_bench', limit: RECENT }),
  });
  protected readonly earlier = computed(() =>
    (this.recent.hasValue() ? this.recent.value().items : []).filter((j) => j.id !== this.job()),
  );

  constructor() {
    let first = true;
    effect(() => {
      const id = this.job();
      untracked(() => {
        if (id) void this.follow(id);
        else this.run.clear();
        // A comparison picked on the page shows under the form: move there.
        if (id && !first)
          afterNextRender(() => document.getElementById('fb-result-title')?.focus(), {
            injector: this.injector,
          });
        first = false;
      });
    });
  }

  private async follow(id: string): Promise<void> {
    if (this.run.jobId() === id) return;
    await this.run.follow(id);
    this.recent.reload();
  }

  protected async start(body: FactorBenchRequest): Promise<void> {
    this.starting.set(true);
    try {
      const { id } = await this.factors.startBench(body);
      // The link names the comparison, so a reload or a shared tab finds it again.
      await this.router.navigate([], { relativeTo: this.route, queryParams: { job: id } });
    } catch {
      return; // toasted by the error interceptor
    } finally {
      this.starting.set(false);
    }
  }

  protected async cancel(jobId: string): Promise<void> {
    this.cancelling.set(true);
    try {
      await this.jobsApi.cancel(jobId);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.cancelling.set(false);
    }
  }

  protected readonly key = (j: Job) => j.id;
  /** "Well-known signals, Chart setups", or the formulas as written. */
  protected readonly factorsOf = (j: Job): string => benchTitle(String(j.params['factors'] ?? ''));

  protected readonly columns: TableColumn<Job>[] = [
    {
      key: 'factors',
      label: msg('Factors'),
      mobile: 'title',
      wrap: true,
      help: false,
      value: this.factorsOf,
    },
    {
      key: 'names',
      label: msg('Names'),
      mobile: 'inline',
      help: false,
      value: (j) => namesOf(j),
    },
    {
      key: 'ahead',
      label: msg('Tested on the next'),
      mobile: 'show',
      help: false,
      value: (j) => Number(j.params['horizon'] ?? 21),
      display: (j) => aheadText(Number(j.params['horizon'] ?? 21)),
      align: 'start',
    },
    {
      key: 'window',
      label: msg('Window'),
      mobile: 'show',
      help: false,
      value: (j) => String(j.params['start'] ?? ''),
      display: (j) =>
        t('{from} to {to}', {
          from: formatDate(String(j.params['start'] ?? '')),
          to: formatDate(String(j.params['end'] ?? '')),
        }),
    },
    { key: 'created_at', label: msg('Started'), format: 'ago', mobile: 'figure', help: false },
    { key: 'status', label: msg('Status'), format: 'status', mobile: 'show', help: false },
  ];
}

function namesOf(j: Job): string {
  const id = j.params['universe_id'];
  if (id) return String(id);
  const n = Array.isArray(j.params['universe']) ? j.params['universe'].length : 0;
  return n === 1 ? t('1 ticker') : t('{n} tickers', { n });
}
