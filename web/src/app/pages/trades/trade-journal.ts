import { ChangeDetectionStrategy, Component, inject, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import type { JournalEntryView } from '../../api/models';
import { TcaService } from '../../api/tca.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { SideTag } from '../../shared/ui/side-tag';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { orderStatusView } from '../orders/order-status';
import { bps1 } from './trades-format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export const JOURNAL_PAGE_SIZE = 25;

/**
 * Cost per order, on Journal > Costs (F16): every order, newest first, with
 * its decision and fill prices, its cost and the notes on it.
 */
@Component({
  selector: 'app-trade-journal',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    DataTable,
    TableCell,
    SideTag,
    StatusPill,
    EmptyState,
    ErrorState,
    LoadingState,
  ],
  styleUrl: './trades.scss',
  template: `
    <section class="page-section section-flush" aria-labelledby="journal-title">
      <header class="section-head">
        <h2 id="journal-title">
          {{ 'Cost per order' | t }}
          @if (latest(); as p) {
            @if (p.total > 0) {
              <span class="count">{{
                (p.total === 1 ? '{n} order' : '{n} orders') | t: { n: p.total }
              }}</span>
            }
          }
        </h2>
        <a class="text-link touch-link" routerLink="/orders">{{ 'See orders' | t }}</a>
      </header>
      <div class="section-body">
        @let page = latest();
        @if (journal.error(); as err) {
          <app-error-state
            [title]="'Could not load the costs' | t"
            [error]="err"
            (retry)="journal.reload()"
          />
        } @else if (!page) {
          <app-loading-state [label]="'Loading the costs' | t" [rows]="6" />
        } @else if (page.items.length === 0) {
          <app-empty-state
            [title]="'No trades yet' | t"
            [message]="'Costs appear after the first filled order.' | t"
          >
            <a class="btn" routerLink="/orders">{{ 'See orders' | t }}</a>
          </app-empty-state>
        } @else {
          <app-data-table
            [caption]="'What each order cost, newest first' | t"
            [rows]="page.items"
            [columns]="columns"
            [rowKey]="rowKey"
            [total]="page.total > page.items.length ? page.total : null"
            [offset]="page.offset"
            [pageSize]="pageSize"
            [busy]="journal.isLoading()"
            (pageChange)="offset.set($event.offset)"
          >
            <ng-template appCell="ticker" [appCellOf]="page.items" let-o>
              <span class="ticker-cell">
                <app-side-tag [side]="o.side" />
                <a class="ticker" [routerLink]="['/orders', o.client_id]">{{ o.ticker }}</a>
              </span>
            </ng-template>
            <ng-template appCell="status" [appCellOf]="page.items" let-o>
              @let st = statusView(o.status);
              <app-status-pill [status]="st.status" [label]="st.label" [tone]="st.tone" />
            </ng-template>
          </app-data-table>
        }
      </div>
    </section>
  `,
})
export class TradeJournal {
  private readonly tca = inject(TcaService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly pageSize = JOURNAL_PAGE_SIZE;
  /** Back to the first page when the portfolio changes. */
  protected readonly offset = queryPage('orders-page', JOURNAL_PAGE_SIZE, this.ctx.selectedId, () =>
    this.ctx.settled(),
  );

  protected readonly journal = resource({
    params: () => ({ offset: this.offset(), portfolio: this.ctx.selectedId() }),
    loader: ({ params }) => this.tca.journal({ limit: JOURNAL_PAGE_SIZE, offset: params.offset }),
  });
  /** The last page stays on screen, dimmed, while the next loads (UX-35). */
  protected readonly latest = keepLatest(this.journal, this.ctx.selectedId);

  protected readonly columns: TableColumn<JournalEntryView>[] = [
    { key: 'ticker', label: msg('Order'), mobile: 'title', priority: 1, hoist: 'never' },
    {
      key: 'cost',
      label: msg('Cost'),
      format: 'money',
      currency: (o) => o.currency,
      // On phones the money cost is the card's figure: it carries its unit.
      mobile: 'figure',
      priority: 1,
      value: (o) => o.shortfall?.is_cost ?? null,
    },
    {
      key: 'cost_bps',
      label: msg('Cost'),
      sub: 'bps',
      help: false,
      format: 'number',
      digits: 1,
      mobile: 'show',
      priority: 1,
      value: (o) => bps1(o.shortfall?.is_bps),
    },
    { key: 'status', label: msg('Status'), mobile: 'inline', facet: true },
    { key: 'quantity', label: msg('Qty'), format: 'quantity' },
    {
      key: 'decision_price',
      label: msg('Decided at'),
      format: 'price',
      currency: (o) => o.currency,
    },
    {
      key: 'fill_price',
      label: msg('Filled at'),
      format: 'price',
      currency: (o) => o.currency,
      value: (o) => o.shortfall?.fill_price ?? null,
    },
    { key: 'notes', label: msg('Notes'), format: 'integer', value: (o) => o.notes.length },
    {
      key: 'decided_at',
      label: msg('Decided'),
      format: 'datetime',
      mobile: 'hide',
      value: (o) => o.decided_at ?? o.created_at,
    },
  ];

  protected readonly rowKey = (o: JournalEntryView) => o.client_id;
  /** The Orders table's words and tones for an order's status ("Partially filled"). */
  protected readonly statusView = orderStatusView;
}
