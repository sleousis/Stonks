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
import type { OrderView } from '../../api/models';
import { OrdersService } from '../../api/orders.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { TcaService } from '../../api/tca.service';
import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { strategyDisplayName } from '../../shared/strategy-names';
import { autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { liveReads } from '../../shared/live-reads';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { ApprovedOrders } from './approved-orders';
import { ManualOrderActions } from './manual-order-actions';
import { OrderSync } from './order-sync';
import { ORDER_STATUS_OPTIONS, statusQuery } from './order-status';
import { OrdersTable } from './orders-table';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { PermissionNote } from '../../shared/ui/permission-note';

const PAGE_SIZE = 50;
/** The journal read that carries the costs of one page of orders. */
const COSTS_LIMIT = 200;

/** Who placed an order: every order, the trading runs', or yours by hand. */
export const ORIGIN_OPTIONS = [
  { value: '', label: msg('Anyone') },
  { value: 'strategy', label: msg('Trading runs') },
  { value: 'manual', label: msg('By hand') },
] as const;

/** The day (YYYY-MM-DD) of the oldest order on a page, for the costs read. */
export function oldestDay(orders: readonly Pick<OrderView, 'created_at'>[]): string | null {
  const days = orders.map((o) => o.created_at.slice(0, 10)).filter(Boolean);
  return days.length ? days.reduce((a, b) => (a < b ? a : b)) : null;
}

/**
 * Orders (F16): the one list of every order, from trading runs and by hand,
 * filtered from the server. Filters live in the URL
 * (`?ticker=&strategy=&origin=&tick=&status=`) so other pages link to a
 * filtered view and the back button restores it. Status is four pills
 * (All, Working, Filled, Not filled). Placed by narrows to the trading runs
 * or to your orders by hand, where a working one can be changed or
 * cancelled. Each order shows what it cost against its decision price. A run
 * (`?tick=`, from a run's page) shows as a chip to clear (PO-09). On phones
 * the fields fold behind a Filter button.
 */
@Component({
  selector: 'app-orders-list-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    ApprovedOrders,
    PermissionNote,
    OrdersTable,
    OrderSync,
    RouterLink,
    ManualOrderActions,
    LoadingState,
    EmptyState,
    ErrorState,
    TickerInput,
    TranslatePipe,
  ],
  template: `
    <section class="page-section section-flush" aria-labelledby="orders-title">
      <!-- Status as filter pills, the other filters on the right. -->
      <div class="toolbar">
        <div class="filter-pills" role="group" [attr.aria-label]="'Show orders by status' | t">
          <button
            type="button"
            class="filter-pill"
            [attr.aria-pressed]="!status()"
            (click)="setFilter('status', '')"
          >
            {{ 'All' | t }}
          </button>
          @for (s of statusOptions; track s.value) {
            <button
              type="button"
              class="filter-pill"
              [attr.aria-pressed]="s.value === status()"
              (click)="setFilter('status', s.value === status() ? '' : s.value)"
            >
              {{ s.label | t }}
            </button>
          }
        </div>
        <button
          type="button"
          class="btn filter-toggle"
          aria-controls="orders-filters"
          [attr.aria-expanded]="filtersOpen()"
          (click)="filtersOpen.set(!filtersOpen())"
        >
          <svg
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            aria-hidden="true"
          >
            <path d="M2.5 4h11M4.5 8h7M6.5 12h3" />
          </svg>
          {{ 'Filter' | t }}
          @if (filterCount()) {
            <span class="count-badge">{{ filterCount() }}</span>
          }
        </button>
        <form
          id="orders-filters"
          class="filters"
          role="search"
          [attr.aria-label]="'Filter orders' | t"
          [class.open]="filtersOpen()"
          (submit)="$event.preventDefault()"
        >
          <app-ticker-input
            [label]="'Ticker' | t"
            idPrefix="f-ticker"
            [single]="true"
            [tickers]="ticker() ? [ticker()!] : []"
            (tickersChange)="setFilter('ticker', $event[0] ?? '')"
          />
          <div class="field">
            <label for="f-origin">{{ 'Placed by' | t }}</label>
            <select
              id="f-origin"
              class="input"
              [value]="origin() ?? ''"
              (change)="setFilter('origin', $any($event.target).value)"
            >
              @for (o of originOptions; track o.value) {
                <option [value]="o.value" [selected]="o.value === (origin() ?? '')">
                  {{ o.label | t }}
                </option>
              }
            </select>
          </div>
          <div class="field">
            <label for="f-strategy">{{ 'Strategy' | t }}</label>
            <select
              id="f-strategy"
              class="input"
              [value]="strategy() ?? ''"
              (change)="setFilter('strategy', $any($event.target).value)"
            >
              <option value="">{{ 'Any strategy' | t }}</option>
              @for (s of strategyOptions(); track s.value) {
                <option [value]="s.value" [selected]="s.value === strategy()">{{ s.label }}</option>
              }
            </select>
          </div>
          @if (hasFilters()) {
            <button type="button" class="btn btn-ghost clear" (click)="clearFilters()">
              {{ 'Clear filters' | t }}
            </button>
          }
        </form>
      </div>

      @if (showsApproved()) {
        <app-approved-orders
          [portfolioId]="portfolioId()"
          [ticker]="ticker() ?? null"
          [strategyId]="strategy() ?? null"
        />
      }

      <header class="section-head">
        <h2 id="orders-title">
          {{ origin() === 'manual' ? ('Your orders by hand' | t) : ('Orders' | t) }}
          @if (page(); as p) {
            <span class="count">{{ '{count} matching' | t: { count: p.total } }}</span>
          }
        </h2>
        @if (tick()) {
          <span class="chip">
            {{ 'One trading run' | t }}
            <button
              type="button"
              class="chip-clear"
              [attr.aria-label]="'Show orders from every run' | t"
              (click)="setFilter('tick', '')"
            >
              <svg
                viewBox="0 0 12 12"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                aria-hidden="true"
              >
                <path d="M3 3l6 6M9 3l-6 6" />
              </svg>
            </button>
          </span>
        }
      </header>

      <div class="section-body">
        <app-order-sync [sync]="sync()" />
        @let p = page();
        @if (auto.stale()) {
          <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
        }
        @if (orders.error(); as err) {
          <app-error-state
            [title]="'Could not load orders' | t"
            [error]="err"
            (retry)="orders.reload()"
          />
        } @else if (!p) {
          <app-loading-state [label]="'Loading orders' | t" [rows]="6" />
        } @else if (p.items.length === 0) {
          @if (hasFilters()) {
            <app-empty-state
              [title]="'No orders match these filters' | t"
              [message]="'Clear a filter or widen the search.' | t"
            >
              <button type="button" class="btn" (click)="clearFilters()">
                {{ 'Clear filters' | t }}
              </button>
            </app-empty-state>
          } @else {
            <app-empty-state
              [title]="'No orders yet' | t"
              [message]="
                'Orders appear here after a trading run, or when you place one by hand with New order.'
                  | t
              "
            >
              @if (canTrade()) {
                <a class="btn btn-primary" routerLink="/orders/new">
                  {{ liveBook() ? ('New order' | t) : ('Place a paper order' | t) }}
                </a>
              } @else {
                <app-permission-note permission="portfolio.trade" [action]="orderAction" />
              }
            </app-empty-state>
          }
        } @else {
          <app-permission-note permission="portfolio.trade" [action]="orderAction" />
          <!-- Re-created per filter set so paging restarts on page one. -->
          @for (k of [filterKey()]; track k) {
            <app-orders-table
              [rows]="p.items"
              [total]="p.total"
              [offset]="p.offset"
              [busy]="orders.isLoading()"
              [pageSize]="pageSize"
              [costs]="costs()"
              [canTrade]="canTrade()"
              [busyId]="actions.busy()"
              (pageChange)="offset.set($event.offset)"
              (changeOrder)="actions.change($event)"
              (cancelOrder)="actions.cancel($event)"
            />
          }
        }
      </div>
    </section>
    <app-manual-order-actions #actions (changed)="reload()" />
  `,
  styleUrl: './orders-views.scss',
})
export class OrdersListPage {
  private readonly ordersApi = inject(OrdersService);
  private readonly tca = inject(TcaService);
  private readonly subscriptionsApi = inject(SubscriptionsService);
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  // Query params, bound by the router.
  readonly ticker = input<string>();
  readonly strategy = input<string>();
  readonly tick = input<string>();
  readonly status = input<string>();
  readonly origin = input<string>();

  protected readonly pageSize = PAGE_SIZE;
  protected readonly statusOptions = ORDER_STATUS_OPTIONS;
  protected readonly originOptions = ORIGIN_OPTIONS;
  protected readonly orderAction = msg('Place, change or cancel an order');
  protected readonly canTrade = computed(() => this.session.can('portfolio.trade'));

  private readonly filters = computed(() => {
    const raw = this.origin();
    const origin: 'manual' | 'strategy' | null =
      raw === 'manual' || raw === 'strategy' ? raw : null;
    return {
      ticker: this.ticker() || null,
      strategy_id: this.strategy() || null,
      tick_id: this.tick() || null,
      status: statusQuery(this.status()),
      origin,
    };
  });
  private readonly portfolioCtx = inject(PortfolioContextService);
  protected readonly filterKey = computed(() =>
    JSON.stringify({ ...this.filters(), portfolio: this.portfolioCtx.selectedId() }),
  );
  protected readonly hasFilters = computed(() => Object.values(this.filters()).some(Boolean));
  /** Filters set in the folded phone form, shown on its button. */
  protected readonly filterCount = computed(
    () => [this.ticker(), this.strategy(), this.filters().origin].filter(Boolean).length,
  );
  protected readonly filtersOpen = signal(false);
  protected readonly portfolioId = computed(() => this.portfolioCtx.selectedId());
  /** Approved orders wait like working ones. A filter they can never match leaves them out. */
  protected readonly showsApproved = computed(
    () =>
      !this.filters().tick_id &&
      this.filters().origin !== 'manual' &&
      (!this.status() || this.status() === 'working'),
  );

  /** The strategies this portfolio follows, by name. A filter from a link stays listed. */
  private readonly follows = resource({ loader: () => this.subscriptionsApi.list() });
  protected readonly strategyOptions = computed(() => {
    const picked = this.portfolioCtx.selectedId();
    const subs = this.follows.hasValue() ? this.follows.value() : [];
    const ids = new Set(
      subs
        .filter((s) => !picked || !s.portfolio_id || s.portfolio_id === picked)
        .map((s) => s.strategy_id),
    );
    const current = this.strategy();
    if (current) ids.add(current);
    return [...ids]
      .map((id) => ({ value: id, label: strategyDisplayName(id) }))
      .sort((a, b) => a.label.localeCompare(b.label));
  });
  protected readonly offset = queryPage('page', PAGE_SIZE, this.filterKey, () =>
    this.portfolioCtx.settled(),
  );

  protected readonly orders = keeping(
    resource({
      params: () => ({
        ...this.filters(),
        ...this.portfolioCtx.query(),
        limit: PAGE_SIZE,
        offset: this.offset(),
      }),
      loader: ({ params }) => this.ordersApi.list(params),
    }),
  );
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly page = keepLatest(this.orders, this.portfolioCtx.selectedId);

  /** How fresh the list is. Quiet: without it the orders still show. */
  private readonly syncRead = keeping(
    resource({
      params: () => this.portfolioCtx.query(),
      loader: () => this.ordersApi.sync(),
    }),
  );
  protected readonly sync = computed(() =>
    this.syncRead.hasValue() ? this.syncRead.value() : null,
  );
  protected readonly liveBook = computed(() => this.portfolioCtx.live());
  protected readonly auto = autoRefresh(() => [this.orders, this.syncRead]);

  /**
   * What the page's orders cost (F16), from the trade journal since the
   * oldest one shown. Quiet: without it the Cost column shows a dash.
   */
  private readonly costRead = resource({
    params: () => {
      const p = this.page();
      const since = p ? oldestDay(p.items) : null;
      return since
        ? {
            since,
            ticker: this.filters().ticker,
            strategy_id: this.filters().strategy_id,
            ...this.portfolioCtx.query(),
          }
        : undefined;
    },
    loader: async ({ params }) => {
      try {
        return (await this.tca.journal({ ...params, limit: COSTS_LIMIT })).items;
      } catch {
        return [];
      }
    },
  });
  protected readonly costs = computed<ReadonlyMap<string, number | null>>(() => {
    const items = this.costRead.hasValue() ? (this.costRead.value() ?? []) : [];
    return new Map(items.map((e) => [e.client_id, e.shortfall?.is_cost ?? null]));
  });

  constructor() {
    liveReads('follows', () => [this.follows]);
    // A ticket that is sent leaves the approved block and joins this list.
    liveReads('tickets', () => [this.orders]);
  }

  protected reload(): void {
    this.orders.reload();
    this.syncRead.reload();
  }

  protected setFilter(
    name: 'ticker' | 'strategy' | 'tick' | 'status' | 'origin',
    raw: string,
  ): void {
    let value: string | null = raw.trim() || null;
    if (value && name === 'ticker') value = value.toUpperCase();
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { [name]: value },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }

  protected clearFilters(): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: {}, replaceUrl: true });
  }
}
