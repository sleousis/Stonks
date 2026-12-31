import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';

import { JobsApiService } from '../../../api/jobs-api.service';
import type {
  FactorView,
  RankedName,
  RankingScoresRequest,
  RankingScoresView,
  WatchlistView,
} from '../../../api/models';
import { RankingsService } from '../../../api/rankings.service';
import { formatDate, formatNumber } from '../../../core/format/format';
import { ApiError, NEEDS_JOB_CODE } from '../../../core/http/api-error';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { JobsService } from '../../../core/jobs/jobs.service';
import { BusyButton } from '../../../shared/ui/busy-button';
import { DataTable, RowDetail, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { JobProgress } from '../../../shared/ui/job-progress';
import { EmptyState, ErrorState } from '../../../shared/ui/states';
import { type Basket, basketError, basketFields } from '../factors/factor-requests';
import { JobFollower } from '../job-follower';
import { defaultWindow } from '../lab-requests';
import { ScoreParts } from './score-parts';

/**
 * Every name's score on a day, best first. Opening a name shows which
 * factors gave it its score. A big universe runs as a background job.
 */
@Component({
  selector: 'app-ranked-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    DataTable,
    EmptyState,
    ErrorState,
    JobProgress,
    RowDetail,
    ScoreParts,
    TranslatePipe,
  ],
  template: `
    <form class="row" novalidate (submit)="$event.preventDefault(); show()">
      <div class="field">
        <label for="rl-date">{{ 'On the close of' | t }}</label>
        <input
          id="rl-date"
          class="input"
          type="date"
          [value]="asOf()"
          [attr.aria-invalid]="tried() && !asOf()"
          [attr.aria-describedby]="tried() && !asOf() ? 'rl-problem' : null"
          (input)="asOf.set($any($event.target).value)"
        />
      </div>
      <button class="btn" type="submit" [appBusy]="loading()">
        {{ loading() ? ('Ranking the names' | t) : ('Rank the names' | t) }}
      </button>
    </form>
    @if (tried() && problem(); as e) {
      <p class="error" id="rl-problem" role="alert">{{ e }}</p>
    }

    @if (run.handle(); as h) {
      @if (!h.done() || h.status() !== 'succeeded') {
        <app-job-progress [label]="'Ranked list' | t" [handle]="h">
          @if (!h.done()) {
            <button
              jobActions
              type="button"
              class="btn btn-ghost"
              [appBusy]="cancelling()"
              (click)="cancel(h.jobId)"
            >
              {{ cancelling() ? ('Cancelling…' | t) : ('Cancel' | t) }}
            </button>
          }
        </app-job-progress>
      }
    }
    @if (error() ?? run.error(); as err) {
      <app-error-state [title]="'Could not rank the names' | t" [error]="err" (retry)="show()" />
    } @else if (view(); as v) {
      @if (v.names.length === 0) {
        <app-empty-state
          [title]="'No scores on this date' | t"
          [message]="
            'None of these names had a value for any factor on that date. Pick a later date or more names.'
              | t
          "
        />
      } @else {
        <p class="small">
          {{
            v.names.length === 1
              ? ('1 name on {date}. 100 is the best score, 0 the worst.'
                | t: { date: date(v.as_of) })
              : ('{n} names on {date}, best first. 100 is the best score, 0 the worst.'
                | t: { n: count(v.names.length), date: date(v.as_of) })
          }}
        </p>
        <app-data-table
          urlKey="names"
          [caption]="'Ranked list on {date}' | t: { date: date(v.as_of) }"
          [rows]="v.names"
          [columns]="columns()"
          [rowKey]="key"
          [rowLabel]="key"
          [pageSize]="25"
          [initialSort]="{ key: 'rank', dir: 'asc' }"
        >
          <ng-template appRowDetail [appRowDetailOf]="v.names" let-row>
            <app-score-parts
              [ref]="ref()"
              [request]="{
                ticker: row.ticker,
                as_of: v.as_of,
                universe: asked().universe,
                universe_id: asked().universe_id,
              }"
              [catalog]="catalog()"
            />
          </ng-template>
        </app-data-table>
      }
      @if (v.unscored.length) {
        <p class="small unscored">
          {{
            v.unscored.length === 1
              ? ('No score for 1 name:' | t)
              : ('No score for {n} names:' | t: { n: count(v.unscored.length) })
          }}
          {{ unscored() }}
        </p>
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .row {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: var(--space-3);
    }
    .small,
    .error {
      margin: 0;
    }
    .small {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .unscored {
      overflow-wrap: anywhere;
    }
  `,
})
export class RankedList {
  private readonly rankings = inject(RankingsService);
  private readonly jobsApi = inject(JobsApiService);

  /** The version to score with: `rks_...@3`. */
  readonly ref = input.required<string>();
  readonly basket = input.required<Basket>();
  readonly watchlists = input<readonly WatchlistView[]>([]);
  readonly catalog = input<ReadonlyMap<string, FactorView>>(new Map());

  protected readonly asOf = signal(defaultWindow().end);
  protected readonly tried = signal(false);
  protected readonly loading = signal(false);
  protected readonly cancelling = signal(false);
  protected readonly error = signal<unknown>(null);
  /** The names the list on screen was asked for: its rows explain the same. */
  protected readonly asked = signal<Pick<RankingScoresRequest, 'universe' | 'universe_id'>>({});
  private readonly direct = signal<RankingScoresView | null>(null);
  protected readonly run = new JobFollower<RankingScoresView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.rankings.scoresResult(this.ref(), id),
  );
  protected readonly view = computed(() => this.direct() ?? this.run.result());
  protected readonly problem = computed(
    () => basketError(this.basket(), this.watchlists()) ?? (this.asOf() ? null : t('Pick a date.')),
  );
  protected readonly unscored = computed(() => {
    const names = this.view()?.unscored ?? [];
    const shown = names.slice(0, 20).join(', ');
    return names.length > 20 ? t('{shown} and {n} more', { shown, n: names.length - 20 }) : shown;
  });

  protected readonly key = (r: RankedName) => r.ticker;
  protected readonly date = formatDate;
  protected readonly count = (n: number) => formatNumber(n, { digits: 0 });
  protected readonly columns = computed<TableColumn<RankedName>[]>(() => [
    { key: 'rank', label: msg('Place'), format: 'integer', align: 'start', help: false },
    { key: 'ticker', label: msg('Ticker'), mobile: 'title', help: false },
    {
      key: 'score',
      label: msg('Score'),
      format: 'number',
      digits: 1,
      mobile: 'figure',
      help: false,
      hoist: 'never',
    },
    {
      key: 'missing_factors',
      label: msg('Factors with no value'),
      format: 'integer',
      help: false,
      value: (r) => r.missing_factors,
      display: (r) =>
        t('{n} of {total}', { n: r.missing_factors, total: this.view()?.factor_count ?? 0 }),
    },
  ]);

  async show(): Promise<void> {
    this.tried.set(true);
    if (this.problem()) return;
    const where = basketFields(this.basket(), this.watchlists());
    const body: RankingScoresRequest = { as_of: this.asOf(), ...where };
    this.loading.set(true);
    this.error.set(null);
    this.direct.set(null);
    this.run.clear();
    this.asked.set(where);
    try {
      this.direct.set(await this.rankings.scores(this.ref(), body));
    } catch (err) {
      if (err instanceof ApiError && err.code === NEEDS_JOB_CODE) await this.inBackground(body);
      else this.error.set(err);
    } finally {
      this.loading.set(false);
    }
  }

  private async inBackground(body: RankingScoresRequest): Promise<void> {
    try {
      await this.run.follow((await this.rankings.startScores(this.ref(), body)).id);
    } catch (err) {
      this.error.set(err);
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
}
