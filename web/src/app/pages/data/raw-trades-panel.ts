import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { RawTradesPlanView, RawTradesResult, StoredDayView } from '../../api/models';
import { RawTradesService } from '../../api/raw-trades.service';
import { errorMessage } from '../../core/http/api-error';
import { formatDate, formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { ToastService } from '../../core/notify/toast.service';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLoaded, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { JobProgress, JobResult } from '../../shared/ui/job-progress';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import {
  STATE_LABEL,
  STATE_TONE,
  fetchOutcome,
  planFacts,
  planNotes,
  planProblem,
  sizeText,
  stateText,
} from './raw-trades-words';
import { SecondsChart } from './seconds-chart';

/**
 * Raw trades (docs/raw-trades.md), for admins: whether the price stream's
 * trades are kept and how full the store is (REQ-LEAD-TICK-1), fetching past
 * days with the calls, size and time shown before it starts
 * (REQ-LEAD-TICK-2), and a chart of seconds of any stored day
 * (REQ-LEAD-TICK-3). The limits are changed in System settings.
 */
@Component({
  selector: 'app-raw-trades-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DataTable,
    ErrorState,
    JobProgress,
    LoadingState,
    RefreshNote,
    RouterLink,
    SecondsChart,
    StatusPill,
    TableCell,
    TickerInput,
    TranslatePipe,
  ],
  styleUrls: ['./data-shared.scss', './raw-trades-panel.scss'],
  template: `
    <section class="page-section" aria-labelledby="raw-trades-title">
      <div class="section-head">
        <h2 id="raw-trades-title">{{ 'Raw trades' | t }}</h2>
        @if (view(); as v) {
          <app-status-pill [status]="v.state" [tone]="tone[v.state]" [label]="label[v.state] | t" />
        }
      </div>
      <p class="lede">
        {{
          'Every single trade of a few tickers. Intraday tests can fill at them, and charts can show seconds.'
            | t
        }}
      </p>

      @if (view() && store.error()) {
        <app-refresh-note [at]="readAt()" (retry)="store.reload()" />
      }
      @if (view() ? null : store.error(); as err) {
        <app-error-state
          [title]="'Could not load the raw trades' | t"
          [error]="err"
          (retry)="store.reload()"
        />
      } @else if (view(); as v) {
        <p class="state">
          {{ stateText(v) }}
          <a class="text-link" routerLink="/ops/settings">{{
            'Change it in System settings' | t
          }}</a>
        </p>
        @if (v.not_streamed?.length) {
          <p class="callout" data-tone="warn" role="status">
            {{
              'The price stream does not follow {tickers}, so nothing is kept for them.'
                | t: { tickers: v.not_streamed.join(', ') }
            }}
          </p>
        }
        <dl class="facts">
          <div>
            <dt>{{ 'Disk space' | t }}</dt>
            <dd class="num">
              {{ '{used} of {max} GB' | t: { used: size(v.bytes), max: number(v.max_gb) } }}
            </dd>
          </div>
          <div>
            <dt>{{ 'Days' | t }}</dt>
            <dd class="num">{{ '{n} of {max}' | t: { n: v.days, max: v.max_days } }}</dd>
          </div>
          @if (v.oldest && v.newest) {
            <div>
              <dt>{{ 'From' | t }}</dt>
              <dd class="num">{{ date(v.oldest) }}</dd>
            </div>
            <div>
              <dt>{{ 'To' | t }}</dt>
              <dd class="num">{{ date(v.newest) }}</dd>
            </div>
          }
        </dl>

        <form
          class="fetch"
          aria-labelledby="raw-fetch-title"
          (submit)="$event.preventDefault(); check()"
        >
          <h3 id="raw-fetch-title">{{ 'Fetch past trades' | t }}</h3>
          <p class="hint">
            {{ 'US listings only, and only with a data plan that includes them.' | t }}
          </p>
          <div class="filters">
            <app-ticker-input
              [label]="'Ticker' | t"
              idPrefix="raw-ticker"
              [single]="true"
              [tickers]="ticker() ? [ticker()!] : []"
              (tickersChange)="setTicker($event[0] ?? null)"
            />
            <div class="field">
              <label for="raw-start">{{ 'From' | t }}</label>
              <input
                id="raw-start"
                class="input num"
                type="date"
                [value]="start()"
                [max]="end() || null"
                (change)="setStart($any($event.target).value)"
              />
            </div>
            <div class="field">
              <label for="raw-end">{{ 'To' | t }}</label>
              <input
                id="raw-end"
                class="input num"
                type="date"
                [value]="end()"
                [min]="start() || null"
                (change)="setEnd($any($event.target).value)"
              />
            </div>
          </div>
          <div class="actions">
            <button
              type="submit"
              class="btn"
              [disabled]="!ready() || checking() || running()"
              [attr.aria-busy]="checking()"
            >
              {{ checking() ? ('Checking…' | t) : ('Check size and time' | t) }}
            </button>
            @if (!ready()) {
              <span class="hint">{{ 'Choose a ticker and both days first.' | t }}</span>
            }
          </div>

          <div aria-live="polite">
            @if (problem(); as why) {
              <p class="callout" data-tone="warn">{{ why }}</p>
            }
            @if (plan(); as p) {
              <dl class="facts plan">
                @for (f of facts(p); track f.label) {
                  <div>
                    <dt>{{ f.label }}</dt>
                    <dd class="num">{{ f.value }}</dd>
                  </div>
                }
              </dl>
              @for (note of notes(p); track note) {
                <p class="hint">{{ note }}</p>
              }
              @if (!problem()) {
                <button
                  type="button"
                  class="btn btn-primary"
                  [disabled]="running()"
                  [attr.aria-busy]="running()"
                  (click)="fetch(p)"
                >
                  {{ running() ? ('Fetching…' | t) : ('Fetch these trades' | t) }}
                </button>
              }
            }
          </div>
        </form>

        @if (job(); as j) {
          <app-job-progress [label]="'Fetching past trades' | t" [handle]="j" [result]="resultRead">
            @if (canCancel(j)) {
              <button
                jobActions
                type="button"
                class="btn btn-ghost"
                [disabled]="cancelling()"
                (click)="cancel(j)"
              >
                {{ cancelling() ? ('Cancelling…' | t) : ('Cancel' | t) }}
              </button>
            }
            @if (resultRead.value(); as r) {
              <p class="job-result">{{ outcome(r) }}</p>
            }
          </app-job-progress>
        }

        @if (v.contents.length) {
          <h3 class="table-title">{{ 'Stored days' | t }}</h3>
          <app-data-table
            urlKey="raw-trades"
            [caption]="'Stored days of raw trades, newest first' | t"
            [rows]="v.contents"
            [columns]="columns"
            [rowKey]="key"
            [pageSize]="10"
            [hoist]="false"
            density="compact"
          >
            <ng-template appCell="ticker" [appCellOf]="v.contents" let-row>
              <button
                type="button"
                class="pick ticker"
                [attr.aria-pressed]="key(row) === openKey()"
                (click)="open.set(key(row) === openKey() ? null : row)"
              >
                {{ row.ticker
                }}<span class="visually-hidden"
                  >, {{ 'chart of {day}' | t: { day: row.day } }}</span
                >
              </button>
            </ng-template>
          </app-data-table>
          @if (open(); as row) {
            <app-seconds-chart [ticker]="row.ticker" [day]="row.day" />
          } @else {
            <p class="hint">{{ 'Choose a ticker to see its seconds.' | t }}</p>
          }
        }
      } @else {
        <app-loading-state [label]="'Loading raw trades' | t" [rows]="3" />
      }
    </section>
  `,
})
export class RawTradesPanel {
  private readonly api = inject(RawTradesService);
  private readonly jobs = inject(JobsService);
  private readonly toasts = inject(ToastService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly store = resource({ loader: () => this.api.view() });
  protected readonly view = keepLoaded(this.store);
  protected readonly readAt = loadedAt(this.store);

  protected readonly label = STATE_LABEL;
  protected readonly tone = STATE_TONE;
  protected readonly stateText = stateText;
  protected readonly size = sizeText;
  protected readonly date = formatDate;
  protected readonly facts = planFacts;
  protected readonly notes = planNotes;
  protected readonly outcome = fetchOutcome;
  protected number(n: number): string {
    return formatNumber(n, { digits: 1 });
  }

  protected readonly ticker = signal<string | null>(null);
  protected readonly start = signal('');
  protected readonly end = signal('');
  protected readonly ready = computed(() => !!this.ticker() && !!this.start() && !!this.end());
  protected readonly checking = signal(false);
  protected readonly plan = signal<RawTradesPlanView | null>(null);
  /** A refusal of the check itself, in the server's words. */
  private readonly refused = signal<string | null>(null);
  protected readonly problem = computed(() => {
    const p = this.plan();
    const v = this.view();
    return this.refused() ?? (p && v ? planProblem(p, v) : null);
  });

  protected readonly starting = signal(false);
  protected readonly job = signal<JobHandle | null>(null);
  protected readonly resultRead = new JobResult<RawTradesResult>();
  protected readonly cancelling = signal(false);
  protected readonly running = computed(() => {
    const j = this.job();
    return this.starting() || (!!j && !j.done());
  });

  /** The stored day whose seconds are drawn. */
  protected readonly open = signal<StoredDayView | null>(null);
  protected readonly key = (row: StoredDayView): string => `${row.day} ${row.ticker}`;
  protected readonly openKey = computed(() => {
    const row = this.open();
    return row ? this.key(row) : null;
  });
  protected readonly columns: TableColumn<StoredDayView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'day', label: msg('Day'), format: 'date' },
    { key: 'trades', label: msg('Trades'), format: 'integer', mobile: 'figure' },
    { key: 'quotes', label: msg('Quotes'), format: 'integer' },
    {
      key: 'fetched',
      label: msg('From'),
      value: (row) => (row.fetched ? t('Data vendor') : t('Price stream')),
    },
  ];

  protected setTicker(ticker: string | null): void {
    this.ticker.set(ticker);
    this.forget();
  }

  protected setStart(day: string): void {
    this.start.set(day);
    this.forget();
  }

  protected setEnd(day: string): void {
    this.end.set(day);
    this.forget();
  }

  /** A changed range needs a new check: old figures would be about other days. */
  private forget(): void {
    this.plan.set(null);
    this.refused.set(null);
  }

  private range() {
    return { ticker: this.ticker() ?? '', start: this.start(), end: this.end() };
  }

  /** What the fetch takes. Asks the vendor for nothing. */
  async check(): Promise<void> {
    if (!this.ready() || this.checking() || this.running()) return;
    this.forget();
    const asked = this.range();
    this.checking.set(true);
    try {
      const plan = await this.api.plan(asked);
      if (JSON.stringify(asked) === JSON.stringify(this.range())) this.plan.set(plan);
    } catch (err) {
      this.refused.set(errorMessage(err));
    } finally {
      this.checking.set(false);
    }
  }

  /** Start the checked fetch and follow it to the end. */
  async fetch(plan: RawTradesPlanView): Promise<void> {
    if (this.running()) return;
    this.starting.set(true);
    this.resultRead.reset();
    try {
      const { ticker, start, end } = plan;
      const started = await this.api.fetch({ ticker, start, end });
      const handle = this.jobs.track(started.id, this.destroyRef);
      this.job.set(handle);
      this.starting.set(false);
      const last = await handle.finished;
      if (last?.status === 'succeeded') {
        const result = await this.resultRead.load(() => this.api.result(started.id));
        if (result) this.toasts.success(fetchOutcome(result), t('Past trades fetched'));
      } else if (last?.status === 'cancelled') {
        this.toasts.info(t('Stopped. The days already stored stay.'));
      }
      this.forget();
      this.store.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.starting.set(false);
    }
  }

  protected canCancel(j: JobHandle): boolean {
    const status = j.status();
    if (status === 'queued') return true;
    return status === 'running' && j.cancellable?.() === true && !j.cancelRequested?.();
  }

  /** Stops after the request in flight, and the days it has stay, so it does not ask. */
  protected async cancel(j: JobHandle): Promise<void> {
    this.cancelling.set(true);
    try {
      await this.api.cancel(j.jobId);
    } catch {
      // Toasted by the error interceptor.
    } finally {
      this.cancelling.set(false);
    }
  }
}
