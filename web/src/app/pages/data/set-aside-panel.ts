import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { ActivatedRoute } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import type { ListQuarantinedBarsData, QuarantinedBarView } from '../../api/models';
import { OperationsService } from '../../api/operations.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { autoRefresh } from '../../shared/auto-refresh';
import { FirstView } from '../../shared/first-view';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepRows, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { humanize } from '../../shared/ui/param-form/param-spec';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { barTime } from './coverage-panel';
import { intervalLabel, sourceLabel } from './data-labels';

export const SET_ASIDE_PAGE_SIZE = 50;

export type SetAsideReason = NonNullable<NonNullable<ListQuarantinedBarsData['query']>['reason']>;

/** Why a price failed the checks, in plain words. */
export const SET_ASIDE_REASON: Readonly<Record<SetAsideReason, string>> = {
  missing_price: msg('A price is missing'),
  non_positive_price: msg('A price is zero or below'),
  high_below_low: msg('The high is below the low'),
  close_out_of_range: msg('The close is outside the high and low'),
  duplicate_timestamp: msg('The same time came twice'),
  price_spike: msg('A one-off price jump'),
};

export function reasonText(reasons: readonly string[]): string {
  return reasons.map((r) => t(SET_ASIDE_REASON[r as SetAsideReason] ?? humanize(r))).join(', ');
}

/**
 * Prices the checks set aside instead of storing (REQ-DATA-QUAL-11), by
 * ticker, day and reason. A list only: an admin puts one back from the
 * command line or the API, with a reason (docs/retention.md).
 */
@Component({
  selector: 'app-set-aside-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    DataTable,
    EmptyState,
    ErrorState,
    RefreshNote,
    LoadingState,
    TickerInput,
  ],
  template: `
    <section class="page-section" aria-labelledby="set-aside-title">
      <div class="section-head">
        <h2 id="set-aside-title">
          {{ 'Prices set aside' | t }}
          @if (shown(); as p) {
            <span class="count num">{{ p.total }}</span>
          }
        </h2>
      </div>
      <!-- Filters only once there is something to filter; each applies at once (F89). -->
      @if (filtered() || (shown()?.total ?? 0) > 0) {
        <div class="filters" role="group" [attr.aria-label]="'Filter the prices set aside' | t">
          <app-ticker-input
            [label]="'Ticker' | t"
            idPrefix="aside-ticker"
            [single]="true"
            [allowSave]="false"
            [tickers]="ticker() ? [ticker()] : []"
            (tickersChange)="ticker.set(($event[0] ?? '').trim().toUpperCase())"
          />
          <div class="field">
            <label for="aside-reason">{{ 'Reason' | t }}</label>
            <select
              id="aside-reason"
              class="input"
              [value]="reason()"
              (change)="reason.set($any($event.target).value)"
            >
              <option value="">{{ 'All' | t }}</option>
              @for (r of reasons; track r.value) {
                <option [value]="r.value">{{ r.label | t }}</option>
              }
            </select>
          </div>
          <div class="field">
            <label for="aside-start">{{ 'From' | t }}</label>
            <input
              id="aside-start"
              class="input num"
              type="date"
              [value]="start()"
              [max]="end() || null"
              (change)="start.set($any($event.target).value)"
            />
          </div>
          <div class="field">
            <label for="aside-end">{{ 'To' | t }}</label>
            <input
              id="aside-end"
              class="input num"
              type="date"
              [value]="end()"
              [min]="start() || null"
              (change)="end.set($any($event.target).value)"
            />
          </div>
          @if (filtered()) {
            <div class="actions">
              <button type="button" class="btn btn-ghost" (click)="reset()">
                {{ 'Show all' | t }}
              </button>
            </div>
          }
        </div>
      }

      @let page = shown();
      @if (page && bars.error()) {
        <app-refresh-note [at]="readAt()" (retry)="bars.reload()" />
      }
      @if (page ? null : bars.error(); as err) {
        <app-error-state
          [title]="'Could not load the prices set aside' | t"
          [error]="err"
          (retry)="bars.reload()"
        />
      } @else if (!page) {
        <app-loading-state [label]="'Loading the prices set aside' | t" [rows]="5" />
      } @else if (page.items.length === 0) {
        @if (filtered()) {
          <app-empty-state
            [title]="'No prices match' | t"
            [message]="'Try another ticker, reason or dates.' | t"
          />
        } @else {
          <app-empty-state
            tone="good"
            [title]="'No prices set aside' | t"
            [message]="
              'Each data update checks its prices. One that fails a check waits here instead of being stored.'
                | t
            "
          />
        }
      } @else {
        <app-data-table
          [caption]="'Prices set aside, newest first' | t"
          [rows]="page.items"
          [columns]="columns"
          [rowKey]="key"
          [total]="page.total"
          [offset]="page.offset"
          [busy]="bars.isLoading()"
          [pageSize]="pageSize"
          (pageChange)="offset.set($event.offset)"
        />
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .filters {
      display: grid;
      gap: var(--space-3);
      align-items: end;
      padding: var(--space-4) 0;
      @include bp.from-tablet {
        grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
      }
    }
    .field,
    .input {
      min-width: 0;
    }
  `,
})
export class SetAsidePanel {
  private readonly ops = inject(OperationsService);

  protected readonly pageSize = SET_ASIDE_PAGE_SIZE;
  protected readonly reasons = Object.entries(SET_ASIDE_REASON).map(([value, label]) => ({
    value,
    label,
  }));
  /** A link from the chat's data-quality mark names the ticker (CHAT-GRND-17). */
  protected readonly ticker = signal(
    (
      inject(ActivatedRoute, { optional: true })?.snapshot?.queryParamMap.get('aside') ?? ''
    ).toUpperCase(),
  );
  protected readonly reason = signal<SetAsideReason | ''>('');
  protected readonly start = signal('');
  protected readonly end = signal('');
  protected readonly filtered = computed(
    () => !!(this.ticker() || this.reason() || this.start() || this.end()),
  );
  /** Back to the first page whenever a filter changes. */
  protected readonly offset = queryPage('aside-page', SET_ASIDE_PAGE_SIZE, () => [
    this.ticker(),
    this.reason(),
    this.start(),
    this.end(),
  ]);

  protected readonly bars = resource({
    params: () => ({
      ticker: this.ticker() || undefined,
      reason: this.reason() || undefined,
      start: this.start() || undefined,
      end: this.end() || undefined,
      limit: SET_ASIDE_PAGE_SIZE,
      offset: this.offset(),
    }),
    loader: ({ params }) => this.ops.setAsidePrices(params),
  });
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly shown = keepRows(this.bars, () =>
    [this.ticker(), this.reason(), this.start(), this.end()].join('|'),
  );
  protected readonly readAt = loadedAt(this.bars);
  protected readonly auto = autoRefresh(() => [this.bars]);

  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.bars);
  }

  protected readonly key = (b: QuarantinedBarView) => String(b.id);
  protected readonly columns: TableColumn<QuarantinedBarView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title', format: 'ticker', hoist: 'never' },
    {
      key: 'timestamp',
      label: msg('Day'),
      format: 'date',
      display: (b) => barTime(b.timestamp, b.interval),
      mobile: 'figure',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'reasons',
      label: msg('Reason'),
      value: (b) => reasonText(b.reasons),
      mobile: 'inline',
      priority: 1,
      wrap: true,
      hoist: 'never',
    },
    { key: 'interval', label: msg('Interval'), value: (b) => intervalLabel(b.interval) },
    { key: 'close', label: msg('Close'), format: 'price', currency: (b) => b.currency },
    {
      key: 'open',
      label: msg('Open'),
      format: 'price',
      currency: (b) => b.currency,
      priority: 3,
      group: msg('As it came'),
    },
    {
      key: 'high',
      label: msg('High'),
      format: 'price',
      currency: (b) => b.currency,
      priority: 3,
      group: msg('As it came'),
    },
    {
      key: 'low',
      label: msg('Low'),
      format: 'price',
      currency: (b) => b.currency,
      priority: 3,
      group: msg('As it came'),
    },
    {
      key: 'volume',
      label: msg('Volume'),
      format: 'integer',
      priority: 3,
      group: msg('As it came'),
    },
    {
      key: 'source',
      label: msg('Source'),
      value: (b) => (b.source ? sourceLabel(b.source) : ''),
      priority: 3,
      group: msg('When'),
    },
    {
      key: 'quarantined_at',
      label: msg('Set aside'),
      format: 'datetime',
      priority: 3,
      group: msg('When'),
    },
  ];

  protected reset(): void {
    this.ticker.set('');
    this.reason.set('');
    this.start.set('');
    this.end.set('');
  }
}
