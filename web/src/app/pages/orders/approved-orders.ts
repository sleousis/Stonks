import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { type TicketView, TicketsService } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import { formatMoney, formatQuantity } from '../../core/format/format';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { keeping } from '../../shared/keep-resource';
import { liveReads } from '../../shared/live-reads';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState } from '../../shared/ui/states';
import { SideTag } from '../../shared/ui/side-tag';
import { ticketStatusDetail } from '../tickets/ticket-words';

/**
 * Orders you approved that are not sent yet (REQ-EXEC-TKT-20). The order
 * list below holds what was placed or sent, so without this an approved
 * order is nowhere until its send time. Each row says where it goes and
 * when, or that nothing is sent. Shows nothing while no order waits.
 */
@Component({
  selector: 'app-approved-orders',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorState, RefreshNote, RouterLink, SideTag, TranslatePipe],
  template: `
    @if (read.refreshError()) {
      <app-refresh-note (retry)="read.reload()" />
    }
    @if (read.error(); as err) {
      <app-error-state
        item
        [title]="'Could not load the orders you approved' | t"
        [error]="err"
        (retry)="read.reload()"
      />
    } @else if (rows().length) {
      <section class="page-section section-flush approved" aria-labelledby="approved-title">
        <header class="section-head">
          <h2 id="approved-title">
            {{ 'Approved, not sent yet' | t }} <span class="count num">{{ rows().length }}</span>
          </h2>
          <a class="text-link" routerLink="/orders/approvals">{{ 'Open Approvals' | t }}</a>
        </header>
        <ul role="list">
          @for (o of rows(); track o.id) {
            <li>
              <span class="what">
                <app-side-tag [side]="o.side" />
                <span class="num">{{ qty(o.quantity) }}</span>
                <strong class="ticker">{{ o.ticker }}</strong>
                <span class="num about">{{ money(o) }}</span>
              </span>
              <span class="detail">{{ detail(o) }}</span>
            </li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    ul {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
      border-top: 1px solid var(--rule);
    }
    li {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    li:last-child {
      margin-bottom: var(--space-5);
    }
    .what {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .about {
      margin-left: auto;
    }
    .detail {
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
  `,
})
export class ApprovedOrders {
  private readonly api = inject(TicketsService);
  private readonly halts = inject(HaltStateService);
  private readonly session = inject(SessionService);

  /** The picked portfolio, the ticker and the strategy the list is filtered to. */
  readonly portfolioId = input<string | null>(null);
  readonly ticker = input<string | null>(null);
  readonly strategyId = input<string | null>(null);

  protected readonly read = keeping(resource({ loader: () => this.api.list('approved') }));
  protected readonly rows = computed(() =>
    (this.read.hasValue() ? this.read.value() : []).filter(
      (o) =>
        (!this.portfolioId() || o.portfolio_id === this.portfolioId()) &&
        (!this.ticker() || o.ticker === this.ticker()) &&
        (!this.strategyId() || o.strategy_id === this.strategyId()),
    ),
  );

  protected readonly qty = formatQuantity;
  protected readonly money = (o: TicketView) =>
    formatMoney(o.notional, { currency: o.currency ?? undefined });
  protected readonly detail = (o: TicketView) =>
    ticketStatusDetail(o, this.halts.active(), this.session.me()?.user_id ?? null);

  constructor() {
    // A sent or expired ticket leaves this list while the page is open.
    liveReads('tickets', () => [this.read]);
  }
}
