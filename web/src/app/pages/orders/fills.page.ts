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
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { FillView, TickRun } from '../../api/models';
import { OrdersService } from '../../api/orders.service';
import { TicksService } from '../../api/ticks.service';
import { formatDate, formatQuantity } from '../../core/format/format';
import { autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { RowDetail } from '../../shared/ui/data-table/row-detail';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { SideTag } from '../../shared/ui/side-tag';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { FillSource, feeCurrency } from './fill-source';
import { tickMode } from './tick-mode';

/** How many recent runs the Trading run filter lists. */
const RUN_CHOICES = 30;

/** "Mon 30 Nov, paper": a run as its trading day and where its orders went. */
export function runChoiceLabel(run: TickRun): string {
  const day = formatDate(run.as_of ?? run.started_at);
  const mode = tickMode(run.summary);
  const where =
    mode === 'dry'
      ? t('dry run')
      : mode === 'live'
        ? t('live')
        : mode === 'paper'
          ? t('paper')
          : '';
  return where ? `${day}, ${where}` : day;
}

const PAGE_SIZE = 50;

/**
 * Columns shared with the tick drill-down. The ticker opens the fill's
 * order; the trading run it came from is in the row detail, so no column
 * repeats "View order" or "View run" on every row.
 */
export const FILL_COLUMNS: TableColumn<FillView>[] = [
  { key: 'ticker', label: msg('Ticker'), mobile: 'title', priority: 1, hoist: 'never' },
  {
    key: 'side',
    label: msg('Side'),
    mobile: 'inline',
    priority: 1,
    hoist: 'never',
    facet: true,
  },
  {
    key: 'value',
    label: msg('Value'),
    format: 'money',
    currency: (f) => f.currency,
    mobile: 'figure',
    priority: 1,
    value: (f) => f.quantity * f.price,
  },
  { key: 'quantity', label: msg('Qty'), format: 'quantity' },
  { key: 'price', label: msg('Price'), format: 'price', currency: (f) => f.currency },
  {
    key: 'fee',
    label: msg('Fee'),
    format: 'money',
    // A broker may charge in another currency than the portfolio's (REQ-EXEC-ORD-7).
    currency: feeCurrency,
  },
  { key: 'filled_at', label: msg('Filled'), format: 'datetime' },
];

/** "Order details: Buy 5 AAA.US", the name of a fill's ticker link. */
export function fillLinkLabel(f: FillView): string {
  const side = f.side === 'sell' ? t('Sell') : f.side === 'buy' ? t('Buy') : '';
  return `${t('Order details:')} ${[side, formatQuantity(f.quantity), f.ticker].filter((x) => x !== '').join(' ')}`;
}

/**
 * Fills received for orders, filtered from the server; filters live in the
 * URL. The run is picked from the recent runs by day and mode, never typed
 * as an id (F70); an order's fills come from its page (`?order=`, a chip).
 */
@Component({
  selector: 'app-fills-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    TranslatePipe,
    RouterLink,
    DataTable,
    TableCell,
    LoadingState,
    EmptyState,
    ErrorState,
    SideTag,
    TickerInput,
    RowDetail,
    FillSource,
  ],
  template: `
    <section class="page-section section-flush" aria-labelledby="fills-title">
      <div class="toolbar">
        <!-- Phones fold the fields behind Filter, as on Orders, so fills show first. -->
        <button
          type="button"
          class="btn filter-toggle"
          aria-controls="fills-filters"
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
          id="fills-filters"
          class="filters"
          role="search"
          [attr.aria-label]="'Filter fills' | t"
          [class.open]="filtersOpen()"
          (submit)="$event.preventDefault()"
        >
          <app-ticker-input
            [label]="'Ticker' | t"
            idPrefix="ff-ticker"
            [single]="true"
            [tickers]="ticker() ? [ticker()!] : []"
            (tickersChange)="setFilter('ticker', $event[0] ?? '')"
          />
          <div class="field">
            <label for="ff-tick">{{ 'Trading run' | t }}</label>
            <select
              id="ff-tick"
              class="input"
              [value]="tick() ?? ''"
              (change)="setFilter('tick', $any($event.target).value)"
            >
              <option value="">{{ 'Any run' | t }}</option>
              @for (r of runOptions(); track r.value) {
                <option [value]="r.value" [selected]="r.value === tick()">{{ r.label | t }}</option>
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

      <header class="section-head">
        <h2 id="fills-title">
          {{ 'Fills' | t }}
          @if (page(); as p) {
            <span class="count">{{ '{count} matching' | t: { count: p.total } }}</span>
          }
        </h2>
        @if (order()) {
          <!-- From an order's page: one order's fills, as a chip to clear. -->
          <span class="chip">
            {{ 'One order' | t }}
            <button
              type="button"
              class="chip-clear"
              [attr.aria-label]="'Show fills of every order' | t"
              (click)="setFilter('order', '')"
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

      @let p = page();
      @if (auto.stale()) {
        <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
      }
      @if (fills.error(); as err) {
        <app-error-state
          [title]="'Could not load fills' | t"
          [error]="err"
          (retry)="fills.reload()"
        />
      } @else if (!p) {
        <app-loading-state [label]="'Loading fills' | t" [rows]="6" />
      } @else if (p.items.length === 0) {
        <app-empty-state
          [title]="hasFilters() ? ('No fills match these filters' | t) : ('No fills yet' | t)"
          [message]="
            hasFilters()
              ? ('Clear a filter or pick another run.' | t)
              : ('Fills are recorded when a real trading run (not a dry run) sends orders the broker fills.'
                | t)
          "
        >
          @if (hasFilters()) {
            <button type="button" class="btn" (click)="clearFilters()">
              {{ 'Clear filters' | t }}
            </button>
          } @else {
            <a class="btn" routerLink="/orders/ticks">{{ 'Go to trading runs' | t }}</a>
          }
        </app-empty-state>
      } @else {
        @for (k of [filterKey()]; track k) {
          <app-data-table
            [caption]="'Fills received for orders' | t"
            [rows]="p.items"
            [columns]="columns"
            [rowKey]="key"
            [total]="p.total"
            [offset]="p.offset"
            [busy]="fills.isLoading()"
            [pageSize]="pageSize"
            [initialSort]="{ key: 'filled_at', dir: 'desc' }"
            (pageChange)="offset.set($event.offset)"
          >
            <ng-template appCell="side" [appCellOf]="p.items" let-f>
              <app-side-tag [side]="f.side" />
            </ng-template>
            <ng-template appCell="ticker" [appCellOf]="p.items" let-f>
              <a
                class="cell-link ticker"
                [routerLink]="['/orders', f.order_client_id]"
                [attr.aria-label]="linkLabel(f)"
                >{{ f.ticker }}</a
              >
            </ng-template>
            <ng-template appRowDetail [appRowDetailOf]="p.items" let-f>
              <app-fill-source [fill]="f" />
            </ng-template>
          </app-data-table>
        }
      }
    </section>
  `,
  styleUrl: './orders-views.scss',
})
export class FillsPage {
  private readonly ordersApi = inject(OrdersService);
  private readonly ticksApi = inject(TicksService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  readonly ticker = input<string>();
  readonly tick = input<string>();
  readonly order = input<string>();

  protected readonly pageSize = PAGE_SIZE;
  protected readonly columns = FILL_COLUMNS;
  protected readonly linkLabel = fillLinkLabel;
  protected readonly key = (f: FillView) => String(f.id);

  private readonly filters = computed(() => ({
    ticker: this.ticker() || null,
    tick_id: this.tick() || null,
    order_client_id: this.order() || null,
  }));
  private readonly portfolioCtx = inject(PortfolioContextService);
  protected readonly filterKey = computed(() =>
    JSON.stringify({ ...this.filters(), portfolio: this.portfolioCtx.selectedId() }),
  );
  protected readonly hasFilters = computed(() => Object.values(this.filters()).some(Boolean));
  /** How many of the folded fields are set, on the phone Filter button. */
  protected readonly filterCount = computed(
    () => [this.ticker(), this.tick()].filter(Boolean).length,
  );
  /** Phones: the filter fields stay folded until Filter is tapped. */
  protected readonly filtersOpen = signal(false);
  protected readonly offset = queryPage('page', PAGE_SIZE, this.filterKey, () =>
    this.portfolioCtx.settled(),
  );

  protected readonly fills = keeping(
    resource({
      params: () => ({
        ...this.filters(),
        ...this.portfolioCtx.query(),
        limit: PAGE_SIZE,
        offset: this.offset(),
      }),
      loader: ({ params }) => this.ordersApi.fills(params),
    }),
  );
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly page = keepLatest(this.fills, this.portfolioCtx.selectedId);
  protected readonly auto = autoRefresh(() => [this.fills]);

  /** Recent runs for the Trading run filter; quiet, the filter just lists fewer. */
  private readonly runs = resource({
    loader: async () => {
      try {
        return (await this.ticksApi.list({ limit: RUN_CHOICES })).items;
      } catch {
        return [] as TickRun[];
      }
    },
  });
  protected readonly runOptions = computed(() => {
    const list = this.runs.hasValue() ? this.runs.value() : [];
    const options = list.map((r) => ({ value: r.id, label: runChoiceLabel(r) }));
    const picked = this.tick();
    // A run from a link that is not among the recent ones stays listed.
    if (picked && !options.some((o) => o.value === picked)) {
      options.push({ value: picked, label: msg('An older run') });
    }
    return options;
  });

  protected setFilter(name: 'ticker' | 'tick' | 'order', raw: string): void {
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
