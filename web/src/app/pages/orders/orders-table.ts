import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { OrderView } from '../../api/models';
import { formatPrice } from '../../core/format/format';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { haltBlockedText } from '../../core/halts/halt-view';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { QtyPipe } from '../../shared/format.pipes';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import {
  DataTable,
  type PageRequest,
  TableCell,
  type TableColumn,
} from '../../shared/ui/data-table/data-table';
import { DetailGroups, RowDetail } from '../../shared/ui/data-table/row-detail';
import { rowStrategyName } from '../../shared/strategy-names';
import { SideTag } from '../../shared/ui/side-tag';
import { canChange } from './manual-order-actions';
import { orderDetail } from './order-detail';
import { OrderStatus, orderReason, stopWords } from './order-status';

/**
 * Orders as a table (cards on phones): used by the orders list and by the
 * trading run drill-down. The ticker opens the order's own page under
 * Orders (costs, fills and notes, F17); each row's detail holds the order
 * type, its cost and a link to the trading run that placed it, so no
 * column repeats "View run". Status shows the rejection reason when the
 * ledger has one. A stop order
 * says so under its ticker in plain words ("Protective stop: sells if the
 * price falls to $90.50"), and its price column shows the stop.
 *
 * `costs` adds a Cost column (F16): what each filled order cost against its
 * decision price, by client id. `canTrade` adds Change and Cancel to the
 * working orders placed by hand, emitted as `changeOrder` and `cancelOrder`.
 */
@Component({
  selector: 'app-orders-table',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    QtyPipe,
    RouterLink,
    DataTable,
    TableCell,
    RowDetail,
    DetailGroups,
    OrderStatus,
    SideTag,
    TranslatePipe,
  ],
  template: `
    <app-data-table
      [caption]="caption() | t"
      [rows]="rows()"
      [columns]="columns()"
      [rowKey]="key"
      [total]="total()"
      [offset]="offset()"
      [pageSize]="pageSize()"
      [busy]="busy()"
      [initialSort]="{ key: 'created_at', dir: 'desc' }"
      (pageChange)="pageChange.emit($event)"
    >
      <ng-template appCell="ticker" [appCellOf]="rows()" let-o>
        <a
          class="cell-link ticker"
          [routerLink]="['/orders', o.client_id]"
          [attr.aria-label]="
            ('Order details:' | t) + ' ' + o.side + ' ' + (o.quantity | qty) + ' ' + o.ticker
          "
          >{{ o.ticker }}</a
        >
        @if (stop(o); as w) {
          <span class="stop-tag" [attr.data-protective]="o.protective ? '' : null">
            <strong>{{ w.label }}:</strong> {{ w.trigger }}
            @if (w.lasts) {
              <span class="stop-lasts">{{ w.lasts }}</span>
            }
          </span>
        }
      </ng-template>
      <ng-template appCell="limit_price" [appCellOf]="rows()" let-o>
        @if (o.stop_price !== null && o.stop_price !== undefined) {
          <span class="num-text">{{ 'Stop {price}' | t: { price: money(o.stop_price, o) } }}</span>
        } @else if (o.asked_limit_price !== null && o.asked_limit_price !== undefined) {
          <span class="num">{{ money(o.asked_limit_price, o) }}</span>
        } @else {
          <span class="muted">{{ 'Market' | t }}</span>
        }
      </ng-template>
      <ng-template appCell="side" [appCellOf]="rows()" let-o>
        <app-side-tag [side]="o.side" />
      </ng-template>
      <ng-template appCell="status" [appCellOf]="rows()" let-o>
        <app-order-status [status]="o.status" [state]="o.state" [reason]="reason(o)" />
      </ng-template>
      <ng-template appRowDetail [appRowDetailOf]="rows()" let-o>
        <app-detail-groups [groups]="detail(o)" />
        @if (linkTicks() && o.tick_id) {
          <p class="detail-links">
            <a class="cell-link" [routerLink]="['/orders/ticks', o.tick_id]">{{
              'Open the trading run' | t
            }}</a>
          </p>
        }
      </ng-template>
      <ng-template appCell="actions" [appCellOf]="rows()" let-o>
        @if (changeable(o)) {
          <span class="row-actions">
            <button
              type="button"
              class="btn btn-ghost btn-compact"
              [disabled]="busyId() === o.client_id || !!held(o)"
              [title]="held(o) ?? ''"
              (click)="changeOrder.emit(o)"
            >
              {{ 'Change' | t
              }}<span class="visually-hidden">
                {{ 'the order for {ticker}' | t: { ticker: o.ticker } }}
                {{ held(o) }}</span
              >
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-compact"
              [disabled]="busyId() === o.client_id"
              (click)="cancelOrder.emit(o)"
            >
              {{ 'Cancel' | t
              }}<span class="visually-hidden">
                {{ 'the order for {ticker}' | t: { ticker: o.ticker } }}</span
              >
            </button>
          </span>
        }
      </ng-template>
    </app-data-table>
  `,
  styleUrl: './orders-views.scss',
})
export class OrdersTable {
  readonly rows = input.required<readonly OrderView[]>();
  readonly caption = input(msg('Orders from trading runs and by hand'));
  /** Server paging: the page's total. Null pages on the client. */
  readonly total = input<number | null>(null);
  readonly offset = input<number | null>(null);
  readonly pageSize = input(50);
  /** The next server page is loading; the current rows stay, dimmed. */
  readonly busy = input(false);
  /** Off inside a tick's own drill-down, where the link would point to itself. */
  readonly linkTicks = input(true);
  /** What each order cost, by client id; null leaves the Cost column out. */
  readonly costs = input<ReadonlyMap<string, number | null> | null>(null);
  /** The person may change and cancel their orders by hand. */
  readonly canTrade = input(false);
  /** The order a change or cancel is working on. */
  readonly busyId = input<string | null>(null);
  readonly pageChange = output<PageRequest>();
  readonly changeOrder = output<OrderView>();
  readonly cancelOrder = output<OrderView>();

  private readonly baseColumns: TableColumn<OrderView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title', priority: 1, hoist: 'never' },
    {
      key: 'side',
      label: msg('Side'),
      mobile: 'inline',
      priority: 1,
      hoist: 'never',
      facet: true,
    },
    { key: 'quantity', label: msg('Qty'), format: 'quantity', mobile: 'figure', priority: 1 },
    // Wraps: a Working or refused order explains itself on a second line.
    {
      key: 'status',
      label: msg('Status'),
      wrap: true,
      mobile: 'inline',
      priority: 1,
      hoist: 'never',
      facet: true,
    },
    {
      key: 'limit_price',
      label: msg('Limit or stop'),
      value: askedPrice,
      mobile: 'hide',
      help: false,
    },
    {
      key: 'strategy_id',
      label: msg('Strategy'),
      value: (o) => (o.origin === 'manual' ? t('By hand') : rowStrategyName(o)),
    },
    // Phones keep the time an order was placed (UX-57). Limit or stop goes instead.
    { key: 'created_at', label: msg('Created'), format: 'datetime' },
  ];
  protected readonly columns = computed<TableColumn<OrderView>[]>(() => {
    const rows = this.rows();
    // The column set stays stable while the trader pages: Limit or stop shows
    // whenever any order here has one (market rows say "Market"), else it
    // waits in the row detail.
    let cols = this.baseColumns.map((c) =>
      c.key === 'limit_price' && !rows.some((o) => askedPrice(o) != null)
        ? { ...c, priority: 3 as const }
        : c,
    );
    // Cost shows whenever the list holds a filled order (what the page promises).
    const costs = this.costs();
    if (costs && rows.some((o) => costs.get(o.client_id) != null || hasFill(o))) {
      const at = cols.findIndex((c) => c.key === 'status') + 1;
      cols = [
        ...cols.slice(0, at),
        {
          key: 'cost',
          label: msg('Cost'),
          format: 'money',
          currency: (o) => o.currency,
          // Against the price when it was decided; filled orders only.
          value: (o) => costs.get(o.client_id) ?? null,
        },
        ...cols.slice(at),
      ];
    }
    if (this.canTrade() && this.rows().some(canChange)) {
      cols = [
        ...cols,
        { key: 'actions', label: msg('Actions'), sortable: false, value: () => null },
      ];
    }
    return cols;
  });
  protected readonly key = (o: OrderView) => o.client_id;
  protected readonly detail = (o: OrderView) => orderDetail(o, this.costs()?.get(o.client_id));
  protected readonly reason = orderReason;
  protected readonly money = (value: number, o: OrderView) => formatPrice(value, o.currency);
  protected readonly stop = (o: OrderView) => stopWords(o, (v) => this.money(v, o));
  private readonly halts = inject(HaltStateService);
  private readonly portfolios = inject(PortfolioContextService);
  /**
   * Why Change is off: a change cancels the order and sends a new one, and a
   * halt would refuse the new one (REQ-UX-STATE-4). Cancel always works.
   */
  protected held(o: OrderView): string | null {
    const book =
      this.portfolios.options().find((p) => p.id === o.portfolio_id) ?? this.portfolios.current();
    if (!book) return null;
    const halt = this.halts.holding()(book.id, o.side);
    return halt ? haltBlockedText(halt, book.name) : null;
  }
  protected readonly changeable = (o: OrderView) => this.canTrade() && canChange(o);
}

/** The stop or limit the order asked for, never the price band's own limit. */
function askedPrice(o: OrderView): number | null {
  return o.stop_price ?? o.asked_limit_price ?? null;
}

/** The order filled, in part or in full. */
function hasFill(o: OrderView): boolean {
  return o.status === 'filled' || o.status === 'partially_filled';
}
