import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';

import { FactorsService } from '../../../api/factors.service';
import type {
  FactorValue,
  FactorValuesRequest,
  FactorValuesView,
  UniverseView,
  WatchlistView,
} from '../../../api/models';
import { JobsApiService } from '../../../api/jobs-api.service';
import { formatNumber } from '../../../core/format/format';
import { ApiError, NEEDS_JOB_CODE } from '../../../core/http/api-error';
import { JobsService } from '../../../core/jobs/jobs.service';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { BusyButton } from '../../../shared/ui/busy-button';
import { DataTable, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { JobProgress } from '../../../shared/ui/job-progress';
import { EmptyState, ErrorState } from '../../../shared/ui/states';
import { JobFollower } from '../job-follower';
import { defaultWindow } from '../lab-requests';
import { BasketPicker } from './basket-picker';
import { FactorSources } from './factor-sources';
import {
  type Basket,
  basketError,
  buildValuesRequest,
  defaultBasket,
  directionText,
} from './factor-requests';

/**
 * A factor's value for every name of a universe, watchlist or typed list,
 * known at the close of a date, best first in the factor's direction.
 */
@Component({
  selector: 'app-factor-values',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    BasketPicker,
    DataTable,
    EmptyState,
    ErrorState,
    FactorSources,
    JobProgress,
    TranslatePipe,
  ],
  template: `
    <form class="form" novalidate (submit)="$event.preventDefault(); show()">
      @if (!sharedBasket()) {
        <app-basket-picker
          idPrefix="fv"
          [basket]="basket()"
          [universes]="universes()"
          [watchlists]="watchlists()"
          [error]="tried() ? basketMessage() : null"
          (basketChange)="basket.set($event)"
        />
      } @else if (tried() && basketMessage(); as e) {
        <p class="error" role="alert">{{ e }}</p>
      }
      <div class="row">
        <div class="field">
          <label for="fv-date">{{ 'On the close of' | t }}</label>
          <input
            id="fv-date"
            class="input"
            type="date"
            [value]="asOf()"
            [attr.aria-invalid]="tried() && !asOf()"
            [attr.aria-describedby]="tried() && !asOf() ? 'fv-date-error' : null"
            (input)="asOf.set($any($event.target).value)"
          />
          @if (tried() && !asOf()) {
            <span class="error" id="fv-date-error">{{ 'Pick a date.' | t }}</span>
          }
        </div>
        <button class="btn" type="submit" [disabled]="!factor()" [appBusy]="loading()">
          {{ loading() ? ('Loading values' | t) : ('Show values' | t) }}
        </button>
      </div>
    </form>

    @if (run.handle(); as h) {
      @if (!h.done() || h.status() !== 'succeeded') {
        <app-job-progress [label]="'Factor values' | t" [handle]="h">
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
      <app-error-state [title]="'Could not load the values' | t" [error]="err" (retry)="show()" />
    } @else if (view(); as v) {
      @if (v.values.length === 0) {
        <app-empty-state
          [title]="'No values on this date' | t"
          [message]="
            'None of these names had enough history on that date. Pick a later date or more names.'
              | t
          "
        />
      } @else {
        <p class="muted small">
          {{ '{n} names on {date}, best first.' | t: { n: v.values.length, date: v.as_of } }}
          {{ direction(v.direction) }}.
        </p>
        <app-data-table
          urlKey="values"
          [caption]="'Values of {factor} on {date}' | t: { factor: v.factor_id, date: v.as_of }"
          [rows]="v.values"
          [columns]="columns"
          [rowKey]="key"
          [pageSize]="25"
          [initialSort]="{ key: 'rank', dir: 'asc' }"
        />
        @if (statements().length) {
          <app-factor-sources [factor]="factor()" [asOf]="v.as_of" [tickers]="names()" />
        }
      }
      @if (v.missing.length) {
        <p class="muted small missing">
          {{
            v.missing.length === 1
              ? ('No value for 1 name:' | t)
              : ('No value for {n} names:' | t: { n: v.missing.length })
          }}
          {{ missingText() }}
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
    .form {
      display: grid;
      gap: var(--space-3);
    }
    .row {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: var(--space-3);
    }
    .small {
      margin: 0;
      font-size: var(--text-sm);
    }
    .missing {
      overflow-wrap: anywhere;
    }
  `,
})
export class FactorValues {
  private readonly factors = inject(FactorsService);
  private readonly jobsApi = inject(JobsApiService);

  /** A library id or a checked formula. */
  readonly factor = input.required<string>();
  readonly universes = input<readonly UniverseView[]>([]);
  readonly watchlists = input<readonly WatchlistView[]>([]);
  /** The page's one basket picker; when set, this section shows none of its own. */
  readonly sharedBasket = input<Basket | null>(null);
  /** The statement tables the factor reads; empty for a factor on prices. */
  readonly statements = input<readonly string[]>([]);

  protected readonly basket = signal<Basket>(defaultBasket());
  private readonly activeBasket = computed(() => this.sharedBasket() ?? this.basket());
  protected readonly asOf = signal(defaultWindow().end);
  protected readonly tried = signal(false);
  protected readonly loading = signal(false);
  protected readonly error = signal<unknown>(null);
  private readonly direct = signal<FactorValuesView | null>(null);
  /** A big universe or a slow formula runs as a background job. */
  protected readonly run = new JobFollower<FactorValuesView>(
    inject(JobsService),
    inject(DestroyRef),
    (id) => this.factors.valuesResult(id),
  );
  protected readonly cancelling = signal(false);
  protected readonly view = computed(() => this.direct() ?? this.run.result());

  protected readonly basketMessage = computed(() =>
    basketError(this.activeBasket(), this.watchlists()),
  );
  /** The names with a value, best first, for the sources picker. */
  protected readonly names = computed(() => (this.view()?.values ?? []).map((v) => v.ticker));
  protected readonly missingText = computed(() => {
    const missing = this.view()?.missing ?? [];
    const shown = missing.slice(0, 20).join(', ');
    return missing.length > 20
      ? t('{shown} and {n} more', { shown, n: missing.length - 20 })
      : shown;
  });

  protected readonly key = (v: FactorValue) => v.ticker;
  protected readonly direction = directionText;
  protected readonly columns: TableColumn<FactorValue>[] = [
    { key: 'rank', label: msg('Rank'), format: 'number', help: false },
    { key: 'ticker', label: msg('Ticker'), mobile: 'title', help: false },
    {
      key: 'value',
      label: msg('Value'),
      align: 'end',
      help: false,
      sortable: false,
      value: (v) => formatNumber(v.value, { digits: 4 }),
    },
  ];

  async show(): Promise<void> {
    this.tried.set(true);
    if (this.basketMessage() || !this.asOf() || !this.factor()) return;
    const body = buildValuesRequest(
      this.factor(),
      this.asOf(),
      this.activeBasket(),
      this.watchlists(),
    );
    this.loading.set(true);
    this.error.set(null);
    this.run.clear();
    try {
      this.direct.set(await this.valuesOrJob(body));
    } catch (err) {
      this.direct.set(null);
      this.error.set(err);
    } finally {
      this.loading.set(false);
    }
  }

  /** The values, or null when they came through the job instead. */
  private async valuesOrJob(body: FactorValuesRequest): Promise<FactorValuesView | null> {
    try {
      return await this.factors.values(body);
    } catch (err) {
      if (!(err instanceof ApiError) || err.code !== NEEDS_JOB_CODE) throw err;
    }
    this.direct.set(null);
    await this.run.follow((await this.factors.startValues(body)).id);
    return null;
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
