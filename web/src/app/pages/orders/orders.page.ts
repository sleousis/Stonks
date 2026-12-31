import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterOutlet } from '@angular/router';
import { filter, map } from 'rxjs';

import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { RefreshStatus, UpdatedAgo } from '../../shared/auto-refresh';
import { ExportButton } from '../../shared/ui/export-button';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { HaltNote } from '../../shared/ui/halt-note';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { LoadingState } from '../../shared/ui/states';
import { OrdersTabs } from './orders-tabs';
import { PermissionNote } from '../../shared/ui/permission-note';

/** Which Orders view an address shows. */
export type OrdersView =
  'orders' | 'approvals' | 'fills' | 'runs' | 'run' | 'new' | 'rebalance' | 'other';

/** The view of an Orders address (query and fragment ignored). */
export function ordersView(url: string): OrdersView {
  const path = url.split(/[?#]/)[0].replace(/\/+$/, '');
  if (path === '/orders') return 'orders';
  if (path === '/orders/approvals') return 'approvals';
  if (path.startsWith('/orders/fills')) return 'fills';
  if (path === '/orders/ticks') return 'runs';
  if (path.startsWith('/orders/ticks/')) return 'run';
  if (path === '/orders/new') return 'new';
  if (path === '/orders/rebalance') return 'rebalance';
  return 'other';
}

/** The standfirst under the title, per view. */
const STANDFIRST: Record<OrdersView, string> = {
  orders: msg('Every order from your trading runs and by hand, with what it cost.'),
  approvals: msg(
    'Orders that wait for your OK, from strategies and the assistant. Nothing goes out until you approve it.',
  ),
  fills: msg('Every fill your orders got, at the price and fee the broker charged.'),
  runs: msg('Each daily run: what the strategies decided and the orders it placed.'),
  run: msg('Each daily run: what the strategies decided and the orders it placed.'),
  new: msg('Place an order by hand. It goes through every check a strategy order does.'),
  rebalance: msg('Plan the trades that bring a portfolio to its target weights.'),
  other: msg('Every order from your trading runs and by hand, with what it cost.'),
};

/**
 * Orders (F36): the tabs are views only (Orders, Approvals, Fills, Trading
 * runs). New order (primary) and Rebalance are header actions, and each
 * opens as a sub-page with a way back. Each CSV sits on its own view. The
 * child routes report their freshness to the header through RefreshStatus.
 * With no portfolio, Orders and Fills point at opening one; Approvals and
 * Trading runs do not need one.
 */
@Component({
  selector: 'app-orders-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PermissionNote,
    RouterOutlet,
    RouterLink,
    PageHeader,
    UpdatedAgo,
    ExportButton,
    OrdersTabs,
    HaltNote,
    NoBook,
    LoadingState,
    TranslatePipe,
  ],
  providers: [RefreshStatus],
  template: `
    <app-page-header
      [title]="title() | t"
      [description]="standfirst() | t"
      [backPath]="subPage() ? '/orders' : null"
      [backLabel]="subPage() ? ('Orders' | t) : null"
    >
      <app-updated-ago [at]="status.updatedAt()" />
      <ng-container ngProjectAs="[actions]">
        @if (!subPage() && book() !== 'none') {
          <a class="btn btn-primary" routerLink="/orders/new">{{ 'New order' | t }}</a>
          <a class="btn" routerLink="/orders/rebalance">{{ 'Rebalance' | t }}</a>
        }
        @if (book() === 'ready') {
          @if (view() === 'orders') {
            <app-export-button kind="orders" [label]="'Orders CSV' | t" [ghost]="true" />
          } @else if (view() === 'fills') {
            <app-export-button kind="fills" [label]="'Fills CSV' | t" [ghost]="true" />
          }
        }
      </ng-container>
    </app-page-header>

    @if (!subPage()) {
      <app-orders-tabs />
    }
    <!-- Approvals says it for each run instead: they can sit in several portfolios. -->
    @if (view() !== 'approvals' && book() === 'ready') {
      <app-halt-note />
    }

    @if (needsNoBook() || book() === 'ready') {
      <router-outlet />
    } @else if (book() === 'none') {
      <app-no-book
        [message]="
          'Orders and fills show here once you have a portfolio. A paper one trades with pretend money.'
            | t
        "
      />
      <app-permission-note permission="portfolio.trade" [action]="orderAction" />
    } @else {
      <app-loading-state [label]="'Loading your portfolios' | t" [rows]="4" />
    }
  `,
  styles: `
    /* The view under the header comes after it. Until then its room is a whole
       screen, so the footer is not in sight to be pushed away (REQ-UX-PAGE-8). */
    :host:has(> router-outlet:last-child),
    :host:has(> app-loading-state) {
      min-height: 100dvh;
    }
  `,
})
export class OrdersPage {
  protected readonly orderAction = msg('Place, change or cancel an order');
  protected readonly status = inject(RefreshStatus);
  private readonly portfolioCtx = inject(PortfolioContextService);
  /** Orders and fills belong to a portfolio: with none, point at opening one (UX-13). */
  protected readonly book = computed(() => bookState(this.portfolioCtx));
  private readonly router = inject(Router);
  private readonly url = toSignal(
    this.router.events.pipe(
      filter((e) => e instanceof NavigationEnd),
      map(() => this.router.url),
    ),
    { initialValue: this.router.url },
  );
  protected readonly view = computed(() => ordersView(this.url()));
  /** New order and Rebalance open as sub-pages with a way back, without the tab row. */
  protected readonly subPage = computed(() => this.view() === 'new' || this.view() === 'rebalance');
  /** Approvals and the runs read no portfolio, so they show without one. */
  protected readonly needsNoBook = computed(() =>
    ['approvals', 'runs', 'run'].includes(this.view()),
  );
  protected readonly title = computed(() => {
    const v = this.view();
    if (v === 'new') return msg('New order');
    if (v === 'rebalance') return msg('Rebalance');
    return msg('Orders');
  });
  protected readonly standfirst = computed(() => STANDFIRST[this.view()]);
}
