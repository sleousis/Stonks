import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  signal,
  output,
  resource,
} from '@angular/core';

import { RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import type { CoverageRow } from '../../api/models';
import { MarketService } from '../../api/market.service';
import { formatDateTime } from '../../core/format/format';
import {
  DataTable,
  RowDetail,
  type SortState,
  TableCell,
  type TableColumn,
} from '../../shared/ui/data-table/data-table';
import { keepRows, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { StatusPill } from '../../shared/ui/status-pill';
import { EmptyDataHints } from './empty-data';
import { intervalLabel, writerLabel } from './data-labels';
import { FRESHNESS_LABEL, FRESHNESS_TONE, type Freshness, behindText } from './freshness';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';

const PAGE_SIZE = 25;
const INTRADAY = /^\d+(m|h)$/;

export interface CoveragePick {
  ticker: string;
  interval: string;
}

/** "2026-09-25" for daily/weekly bars, a local date and time for intraday. */
export function barTime(timestamp: string, interval: string): string {
  return INTRADAY.test(interval) ? formatDateTime(timestamp) : timestamp.slice(0, 10);
}

/** The coverage list's sort columns the server takes. */
const SERVER_SORT: Readonly<Record<string, string>> = {
  ticker: 'ticker',
  interval: 'interval',
  first_bar: 'first_bar',
  last_bar: 'last_bar',
  rows: 'rows',
};
const FRESHNESS: readonly Freshness[] = ['fresh', 'stale', 'old'];

/**
 * First and last price and the count per ticker and interval, with how
 * fresh the series is. The ticker opens it in Charts; the row's detail
 * shows its prices here. A list that fits on one page sorts and hoists in
 * the browser; a longer one sorts and filters on the server.
 */
@Component({
  selector: 'app-coverage-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    DataTable,
    TableCell,
    RowDetail,
    StatusPill,
    ModeStamp,
    LoadingState,
    EmptyState,
    ErrorState,
    RefreshNote,
    RouterLink,
  ],
  styleUrls: ['./data-shared.scss'],
  template: `
    <section class="page-section section-flush" aria-labelledby="coverage-title">
      <div class="section-head">
        <h2 id="coverage-title">
          {{ 'Coverage' | t }}
          @if (ticker(); as t) {
            <span class="count num">{{ t }}</span>
          } @else if (page(); as p) {
            <span class="count num"
              >{{ p.total }} <span class="visually-hidden">{{ 'series' | t }}</span></span
            >
          }
        </h2>
        @if (ticker()) {
          <button type="button" class="btn btn-ghost" (click)="cleared.emit()">
            {{ 'Show all tickers' | t }}
          </button>
        }
      </div>
      @if (!ticker()) {
        <div class="filters">
          <div class="field">
            <label for="coverage-q">{{ 'Ticker' | t }}</label>
            <input
              id="coverage-q"
              class="input"
              type="search"
              [placeholder]="'Part of a ticker' | t"
              autocomplete="off"
              spellcheck="false"
              [value]="q()"
              (input)="q.set($any($event.target).value)"
            />
          </div>
          <div class="field">
            <label for="coverage-freshness">{{ 'Freshness' | t }}</label>
            <select
              id="coverage-freshness"
              class="input"
              [value]="freshness()"
              (change)="freshness.set($any($event.target).value)"
            >
              <option value="">{{ 'Any' | t }}</option>
              @for (f of freshnessValues; track f) {
                <option [value]="f">{{ label[f] | t }}</option>
              }
            </select>
          </div>
        </div>
      }
      @if (page() && list.error()) {
        <app-refresh-note [at]="readAt()" (retry)="list.reload()" />
      }
      @if (page() ? null : list.error(); as err) {
        <app-error-state
          [title]="'Could not load coverage' | t"
          [error]="err"
          (retry)="list.reload()"
        />
      } @else if (!page()) {
        <app-loading-state [label]="'Loading coverage' | t" [rows]="5" />
      } @else if (rows().length === 0) {
        @if (filtered()) {
          <app-empty-state
            [title]="'No series match' | t"
            [message]="'No stored prices match this ticker and freshness.' | t"
          >
            <button type="button" class="btn" (click)="clearFilters()">
              {{ 'Clear filters' | t }}
            </button>
          </app-empty-state>
        } @else {
          <app-empty-state
            [title]="
              ticker()
                ? ('No price data for {ticker}' | t: { ticker: ticker() ?? '' })
                : ('No price data yet' | t)
            "
            [message]="hints.firstLoad() | t"
          />
        }
      } @else {
        <app-data-table
          [caption]="
            ticker()
              ? ('Prices stored for {ticker} per interval' | t: { ticker: ticker() ?? '' })
              : ('Prices stored per ticker and interval' | t)
          "
          [rows]="rows()"
          [columns]="columns"
          [rowKey]="key"
          [rowLabel]="rowLabel"
          [total]="clientMode() ? null : (page()?.total ?? null)"
          [offset]="clientMode() ? null : (page()?.offset ?? null)"
          [serverSort]="!clientMode()"
          [hoist]="clientMode() && !filtered()"
          filter="off"
          density="compact"
          [busy]="list.isLoading()"
          [pageSize]="clientMode() ? 0 : pageSize"
          [initialSort]="ticker() ? { key: 'interval', dir: 'asc' } : sort()"
          (sortChange)="sortBy($event)"
          (pageChange)="offset.set($event.offset)"
        >
          <ng-template appCell="ticker" [appCellOf]="rows()" let-row>
            <!-- Charts is the price viewer; Data keeps the raw rows (F64). -->
            <a class="table-link ticker" [routerLink]="['/charts', row.ticker]"
              >{{ row.ticker
              }}<span class="visually-hidden"
                >, {{ intervalText(row.interval) }}, {{ 'open in Charts' | t }}</span
              ></a
            >
            @if (liveTickers().has(row.ticker)) {
              <!-- Real money depends on this series (REQ-DATA-FRESH-8). -->
              <app-mode-stamp size="sm" [live]="true" />
              <span class="visually-hidden">{{ 'held by a live portfolio' | t }}</span>
            }
          </ng-template>
          <ng-template appCell="freshness" [appCellOf]="rows()" let-row>
            <app-status-pill
              [status]="row.freshness"
              [tone]="tone[row.freshness]"
              [label]="label[row.freshness] | t"
            />
            @if (behind(row); as why) {
              <span class="behind" [attr.data-tone]="tone[row.freshness]">{{ why }}</span>
            }
          </ng-template>
          <ng-template appRowDetail [appRowDetailOf]="rows()" let-row>
            <dl class="detail-facts">
              <div>
                <dt>{{ 'First price' | t }}</dt>
                <dd class="num">{{ bar(row.first_bar, row.interval) }}</dd>
              </div>
              <div>
                <dt>{{ 'Last price' | t }}</dt>
                <dd class="num">{{ bar(row.last_bar, row.interval) }}</dd>
              </div>
              @if (row.source) {
                <div>
                  <dt>{{ 'Last written by' | t }}</dt>
                  <dd>
                    {{ writer(row.source) }}
                  </dd>
                </div>
              }
            </dl>
            <button
              type="button"
              class="btn"
              (click)="picked.emit({ ticker: row.ticker, interval: row.interval })"
            >
              {{ 'Show the prices of {ticker} here' | t: { ticker: row.ticker } }}
            </button>
          </ng-template>
        </app-data-table>
      }
    </section>
  `,
  styles: `
    .behind {
      display: block;
      margin-top: var(--space-1);
      color: var(--warn);
      font-size: var(--text-xs);
    }
    .behind[data-tone='negative'] {
      color: var(--loss);
    }
    .detail-facts {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-3) var(--space-6);
      margin: 0 0 var(--space-3);
    }
    .detail-facts dt {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .detail-facts dd {
      margin: 0;
    }
    .btn {
      min-height: var(--touch-min);
    }
  `,
})
export class CoveragePanel {
  private readonly market = inject(MarketService);

  readonly ticker = input<string | null>(null);
  /** Bump to refetch (after a data update). */
  readonly refresh = input(0);
  /** Tickers one of the reader's live portfolios holds. */
  readonly liveTickers = input<ReadonlySet<string>>(new Set());
  readonly picked = output<CoveragePick>();
  readonly cleared = output<void>();

  protected readonly hints = inject(EmptyDataHints);
  protected readonly pageSize = PAGE_SIZE;
  protected readonly tone = FRESHNESS_TONE;
  protected readonly label = FRESHNESS_LABEL;
  protected readonly behind = behindText;
  protected readonly freshnessValues = FRESHNESS;
  protected readonly intervalText = intervalLabel;
  protected readonly bar = barTime;
  protected readonly writer = writerLabel;
  protected readonly q = signal('');
  protected readonly freshness = signal<Freshness | ''>('');
  protected readonly sort = signal<SortState | null>(null);
  /** Back to the first page whenever the ticker, a filter or the sort changes. */
  protected readonly offset = queryPage('coverage-page', PAGE_SIZE, () => [
    this.ticker(),
    this.q(),
    this.freshness(),
    this.sort(),
  ]);
  protected readonly filtered = computed(() => !!this.q().trim() || !!this.freshness());

  protected readonly list = resource({
    params: () => {
      const ticker = this.ticker();
      this.refresh();
      if (ticker) return { ticker, limit: 100, offset: 0 };
      const sort = this.sort();
      return {
        limit: PAGE_SIZE,
        offset: this.offset(),
        q: this.q().trim() || undefined,
        freshness: this.freshness() || undefined,
        sort: sort ? (SERVER_SORT[sort.key] as 'ticker') : undefined,
        dir: sort?.dir,
      };
    },
    loader: ({ params }) => this.market.coverage(params),
  });

  constructor() {
    // The page shows its first view once this is read too.
    inject(FirstView, { optional: true })?.wait(this.list);
  }
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly page = keepRows(this.list, () =>
    [this.ticker(), this.q(), this.freshness()].join('|'),
  );
  protected readonly readAt = loadedAt(this.list);

  /** Every series fits on one page: the browser sorts and finds what is the same in every row. */
  protected readonly clientMode = computed(() => {
    const page = this.page();
    return !!this.ticker() || (!!page && page.offset === 0 && page.total <= PAGE_SIZE);
  });

  protected readonly rows = computed<CoverageRow[]>(() => this.page()?.items ?? []);

  protected readonly columns: TableColumn<CoverageRow>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title', format: 'ticker', hoist: 'never' },
    {
      key: 'freshness',
      label: msg('Freshness'),
      // Old first when sorted high to low; the server sorts by the last price.
      value: (r) => FRESHNESS.indexOf(r.freshness),
      mobile: 'inline',
      priority: 1,
    },
    {
      key: 'last_bar',
      label: msg('Last price'),
      // A date format sets the cell in mono; the text stays the bar time.
      format: 'date',
      value: (r) => r.last_bar,
      display: (r) => barTime(r.last_bar, r.interval),
      mobile: 'figure',
    },
    {
      key: 'interval',
      label: msg('Interval'),
      value: (r) => intervalLabel(r.interval),
      mobile: 'inline',
    },
    { key: 'rows', label: msg('Prices'), format: 'integer' },
    {
      key: 'first_bar',
      label: msg('First price'),
      format: 'date',
      value: (r) => r.first_bar,
      display: (r) => barTime(r.first_bar, r.interval),
    },
  ];
  protected readonly key = (r: CoverageRow) => `${r.ticker}|${r.interval}`;
  protected readonly rowLabel = (r: CoverageRow) => `${r.ticker} ${intervalLabel(r.interval)}`;

  protected sortBy(sort: SortState): void {
    // The server has no freshness column: the age of the last price orders the same way.
    const key = sort.key === 'freshness' ? 'last_bar' : sort.key;
    const dir = sort.key === 'freshness' ? (sort.dir === 'asc' ? 'desc' : 'asc') : sort.dir;
    this.sort.set({ key, dir });
  }

  protected clearFilters(): void {
    this.q.set('');
    this.freshness.set('');
  }
}
