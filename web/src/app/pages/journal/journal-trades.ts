import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import { JournalService } from '../../api/journal.service';
import type { ListJournalTradesData } from '../../api/generated/types.gen';
import type { JournalTradeView } from '../../api/models';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import {
  DataTable,
  type SortState,
  TableCell,
  type TableColumn,
} from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { FirstTrade } from '../../shared/ui/first-trade';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import {
  exitLabel,
  formatHolding,
  formatR,
  planLabel,
  sleeveLabel,
  sourceLabel,
} from './journal-format';
import { JournalFilterBar, filterQuery, journalFilterState } from './journal-filters';
import { JournalOrphans } from './journal-orphans';
import { formatDate } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export const TRADES_PAGE_SIZE = 25;

type TradeQuery = NonNullable<ListJournalTradesData['query']>;

/**
 * Every round trip of the picked portfolio: open first, then newest exit
 * first. The filters live in the URL (REQ-BOOKS-JRN-21).
 */
@Component({
  selector: 'app-journal-trades',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    DataTable,
    TableCell,
    JournalFilterBar,
    FirstTrade,
    EmptyState,
    ErrorState,
    LoadingState,
    JournalOrphans,
  ],
  styleUrl: './journal.scss',
  template: `
    <section class="page-section section-flush" aria-labelledby="trips-title">
      <header class="section-head">
        <h2 id="trips-title">
          {{ 'Trades' | t }}
          @if (latest(); as p) {
            <span class="count num">{{ p.total }}</span>
          }
        </h2>
      </header>
      <app-journal-filters [state]="filters" [withStatus]="true" />
      @let page = latest();
      @if (trades.error(); as err) {
        <app-error-state
          [title]="'Could not load your trades' | t"
          [error]="err"
          (retry)="trades.reload()"
        />
      } @else if (!page) {
        <app-loading-state [label]="'Loading your trades' | t" [rows]="6" />
      } @else if (page.items.length === 0 && filtered()) {
        <app-empty-state
          [title]="'No trades match these filters' | t"
          [message]="'Change or clear the filters to see more trades.' | t"
        />
      } @else if (page.items.length === 0) {
        <app-first-trade
          [message]="
            'Each trade runs from the fill that opened it to the fill that closed it, and shows here once an order fills. R is the result in the risk you took to your first stop: +2R made twice what you risked.'
              | t
          "
        />
      } @else {
        <app-data-table
          [caption]="'Your trades. A partial exit is its own line.' | t"
          [rows]="page.items"
          [columns]="columns()"
          [rowKey]="rowKey"
          [total]="page.total"
          [offset]="page.offset"
          [pageSize]="pageSize"
          [busy]="trades.isLoading()"
          [serverSort]="true"
          (sortChange)="sort.set($event)"
          (pageChange)="offset.set($event.offset)"
        >
          <ng-template appCell="ticker" [appCellOf]="page.items" let-t>
            <a class="trade-link" [routerLink]="['/journal/trades', t.trade_id]"
              ><span class="ticker">{{ t.ticker }}</span>
              <span class="muted">{{ t.side === 'short' ? ('short' | t) : ('long' | t) }}</span></a
            >
          </ng-template>
        </app-data-table>
      }
    </section>
    <app-journal-orphans />
  `,
})
export class JournalTrades {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly pageSize = TRADES_PAGE_SIZE;
  protected readonly filters = journalFilterState();
  readonly status = computed(() => this.filters.filters().status ?? 'all');
  /** Any filter beyond All narrows the list. */
  protected readonly filtered = computed(
    () => this.status() !== 'all' || Object.keys(filterQuery(this.filters.filters())).length > 0,
  );
  /** The server sort: the order holds across every page. */
  readonly sort = signal<SortState | null>(null);
  /** Back to the first page when the portfolio, the filter or the sort changes. */
  protected readonly offset = queryPage(
    'page',
    TRADES_PAGE_SIZE,
    () => [this.ctx.selectedId(), this.filters.filters(), this.sort()],
    () => this.ctx.settled(),
  );

  protected readonly trades = resource({
    params: () => ({
      offset: this.offset(),
      filters: filterQuery(this.filters.filters(), { status: true }),
      portfolio: this.ctx.selectedId(),
      sort: this.sort(),
    }),
    loader: ({ params }) =>
      this.journal.trades({
        ...params.filters,
        limit: TRADES_PAGE_SIZE,
        offset: params.offset,
        ...tradeSort(params.sort),
      }),
  });
  protected readonly latest = keepLatest(this.trades, this.ctx.selectedId);

  /** Open trades have no R or exit yet, so the Open filter leaves those columns out. */
  protected readonly columns = computed(() =>
    this.status() === 'open' ? COLUMNS.filter((c) => !CLOSED_ONLY.has(c.key)) : COLUMNS,
  );

  protected readonly rowKey = (t: JournalTradeView) => t.leg_id;
}

const CLOSED_ONLY = new Set(['r_multiple', 'exit']);

/** Columns the trades API sorts on, across every page (`sort` and `dir`). */
const SERVER_SORT: Readonly<Record<string, NonNullable<TradeQuery['sort']>>> = {
  pnl: 'pnl',
  holding_days: 'held',
  entry_at: 'entered',
  r_multiple: 'r',
};

/** The API sort for a sorted column; a column the API cannot sort keeps the default order. */
export function tradeSort(sort: SortState | null): Pick<TradeQuery, 'sort' | 'dir'> {
  const key = sort ? SERVER_SORT[sort.key] : undefined;
  return key && sort ? { sort: key, dir: sort.dir } : {};
}

/**
 * The trade, its result and how long it was held decide; the strategy,
 * entry and exit support. Plan and tags are often empty, so they sit in
 * the row detail with the review.
 */
const COLUMNS: TableColumn<JournalTradeView>[] = [
  { key: 'ticker', label: msg('Trade'), mobile: 'title', priority: 1, hoist: 'never' },
  {
    key: 'pnl',
    label: msg('P&L'),
    format: 'signedMoney',
    tone: true,
    currency: (t) => t.currency,
    mobile: 'figure',
    priority: 1,
    hoist: 'never',
  },
  {
    key: 'r_multiple',
    label: 'R',
    // The glossary's R: the result in the risk taken to the first stop (F129).
    help: 'R',
    format: 'number',
    tone: true,
    display: (t) => formatR(t.r_multiple),
  },
  {
    key: 'holding_days',
    label: msg('Held'),
    priority: 1,
    value: (t) => t.holding_days,
    display: (t) => formatHolding(t.holding_days),
  },
  {
    key: 'sleeve',
    label: msg('Strategy'),
    // A synced or imported trade says where it came from (REQ-BOOKS-JRN-14).
    value: (t) => {
      const from = sourceLabel(t.source);
      const sleeve = sleeveLabel(t.sleeve, t.sleeve_name);
      return from ? `${sleeve}, ${from}` : sleeve;
    },
  },
  { key: 'entry_at', label: msg('Entered'), format: 'date', mobile: 'hide' },
  {
    key: 'exit',
    label: msg('Exit'),
    // An open trade's result rests on a close: say which day's (REQ-BOOKS-X-12).
    value: (row) =>
      row.is_open && row.mark_date
        ? t('Open, at the close of {day}', { day: formatDate(row.mark_date) })
        : exitLabel(row.exit_trigger, row.is_open),
  },
  {
    key: 'plan',
    label: msg('Plan'),
    priority: 3,
    group: msg('Review'),
    value: (t) => planLabel(t.followed_plan),
  },
  {
    key: 'tags',
    label: msg('Tags'),
    priority: 3,
    group: msg('Review'),
    format: 'tags',
    tags: (t) => [...t.tags, ...t.mistakes],
    value: (t) => [...t.tags, ...t.mistakes].join(', '),
  },
];
