import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { TicketView } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import { formatMoney, formatNumber } from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { TicketCountService } from '../../core/tickets/ticket-count.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { SideTag } from '../../shared/ui/side-tag';
import { RejectSheet } from '../tickets/reject-sheet';
import { TicketActions, ticketsWhat } from '../tickets/ticket-actions';
import { HomeStore } from './home-store';

/** Today lists this many tickets; the rest are on Approvals. */
export const WAITING_SHOWN = 3;

/** "2 orders wait for you", "1 order and 1 suggested order wait for you". */
export function waitingLine(tickets: number, suggested: number): string {
  const parts: string[] = [];
  if (tickets) parts.push(`${tickets} ${tickets === 1 ? 'order' : 'orders'}`);
  if (suggested) parts.push(`${suggested} suggested ${suggested === 1 ? 'order' : 'orders'}`);
  const total = tickets + suggested;
  return `${parts.join(' and ')} ${total === 1 ? 'waits' : 'wait'} for you.`;
}

/**
 * Waiting for you (F1): the orders that wait for the trader's OK, at the top
 * of Today and only while something waits. Each ticket has Approve and Reject
 * one tap away (Approve asks for a fresh code, Reject for a reason), the
 * rest and the assistant's suggested orders are one link away on Approvals.
 * Real money is brass: a live ticket's amount and its Approve button.
 */
@Component({
  selector: 'app-waiting-block',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, SideTag, ModeStamp, RejectSheet],
  template: `
    @if (count() > 0) {
      <section class="waiting band" aria-labelledby="home-waiting">
        <header class="head">
          <h2 id="home-waiting">
            Waiting for you <span class="count-badge">{{ count() }}</span>
          </h2>
          <a class="text-link" routerLink="/orders/approvals">Open Approvals</a>
        </header>
        <p class="line">{{ line() }} Nothing goes to your broker until you approve it.</p>
        @if (shown().length) {
          <ul class="tickets">
            @for (t of shown(); track t.id) {
              <li class="ticket-row" [class.live]="isLive(t)">
                <span class="order">
                  <app-side-tag [side]="t.side" />
                  <span class="num">{{ qty(t.quantity) }}</span>
                  <strong class="ticker">{{ t.ticker }}</strong>
                  <app-mode-stamp size="sm" [live]="isLive(t)" [stage]="stageOf(t)" />
                </span>
                <span class="about num" [class.brass]="isLive(t)">
                  <span class="visually-hidden">About </span>{{ money(t) }}
                </span>
                <span class="actions">
                  <button
                    type="button"
                    class="btn btn-compact"
                    [disabled]="!canReject() || busy() === t.id"
                    (click)="reject(t)"
                  >
                    Reject<span class="visually-hidden"> {{ what(t) }}</span>
                  </button>
                  <button
                    type="button"
                    class="btn btn-compact"
                    [class.btn-live]="isLive(t)"
                    [class.btn-primary]="!isLive(t)"
                    [disabled]="!canApprove() || busy() === t.id"
                    (click)="approve(t)"
                  >
                    Approve<span class="visually-hidden"> {{ what(t) }}</span>
                  </button>
                </span>
              </li>
            }
          </ul>
        }
        @if (more() > 0) {
          <a class="text-link more" routerLink="/orders/approvals"
            >See all {{ count() }} on Approvals</a
          >
        }
      </section>
      <app-reject-sheet />
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .waiting {
      display: grid;
      gap: var(--space-3);
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
    }
    h2 {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
    }
    .line {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .tickets {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    /* One ticket per line: the order, its amount, then Reject and Approve. */
    .ticket-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      align-items: center;
      gap: var(--space-2) var(--space-4);
      min-height: var(--row-h);
      padding-block: var(--space-2);
      border-top: 1px solid var(--accent-line);
    }
    .order {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .about {
      font-weight: var(--weight-semibold);
      text-align: right;
    }
    .actions {
      display: flex;
      gap: var(--space-2);
    }
    .more {
      justify-self: start;
    }
    /* Phones: the order and amount on one line, the two actions under it. */
    @include bp.phone {
      .ticket-row {
        grid-template-columns: minmax(0, 1fr) auto;
      }
      .actions {
        grid-column: 1 / -1;
        display: grid;
        grid-template-columns: 1fr 1fr;
      }
      .actions .btn {
        min-height: var(--touch-min);
      }
    }
    @include bp.coarse {
      .actions .btn {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class WaitingBlock {
  private readonly actions = inject(TicketActions);
  private readonly session = inject(SessionService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly ticketCount = inject(TicketCountService);
  private readonly rejectSheet = viewChild(RejectSheet);
  private readonly store = inject(HomeStore);

  constructor() {
    this.store.need('waiting');
  }

  /** New tickets arrive after a trading run. */
  protected readonly auto = autoRefresh(() => [this.store.tickets, this.store.suggested], {
    triggers: [inject(TradingDayService).runsPassed],
  });

  private readonly waiting = computed(() =>
    this.store.tickets.hasValue() ? (this.store.tickets.value() ?? []) : [],
  );
  private readonly suggestedCount = computed(() =>
    this.store.suggested.hasValue() ? (this.store.suggested.value() ?? 0) : 0,
  );
  protected readonly count = computed(() => this.waiting().length + this.suggestedCount());
  protected readonly shown = computed(() => this.waiting().slice(0, WAITING_SHOWN));
  protected readonly more = computed(() => this.count() - this.shown().length);
  protected readonly line = computed(() =>
    waitingLine(this.waiting().length, this.suggestedCount()),
  );
  protected readonly canApprove = computed(() => this.session.can('orders.approve'));
  protected readonly canReject = computed(() => this.session.can('portfolio.trade'));
  protected readonly busy = signal<string | null>(null);

  protected readonly qty = (v: number) => formatNumber(v);
  protected readonly what = (t: TicketView) => ticketsWhat([t], t.portfolio_name);
  protected money(t: TicketView): string {
    const currency = this.portfolios.options().find((p) => p.id === t.portfolio_id)?.base_currency;
    return formatMoney(t.notional, { currency });
  }

  protected isLive(t: TicketView): boolean {
    const book = this.portfolios.options().find((p) => p.id === t.portfolio_id);
    // Unknown book: treat as real money, the safe way round.
    return book ? book.trading === 'live' : true;
  }

  protected stageOf(t: TicketView): string | null {
    return this.portfolios.options().find((p) => p.id === t.portfolio_id)?.live_stage ?? null;
  }

  protected async approve(t: TicketView): Promise<void> {
    if (this.busy()) return;
    this.busy.set(t.id);
    try {
      const done = await this.actions.approve([t], t.portfolio_name);
      if (done !== 'declined') this.decided();
    } finally {
      this.busy.set(null);
    }
  }

  protected async reject(t: TicketView): Promise<void> {
    const sheet = this.rejectSheet();
    if (!sheet || this.busy()) return;
    const reason = await sheet.open(this.what(t), this.isLive(t));
    if (reason === null) return;
    this.busy.set(t.id);
    try {
      await this.actions.reject(t, reason);
      this.decided();
    } finally {
      this.busy.set(null);
    }
  }

  /** Read again, and keep the nav badge in step. */
  private decided(): void {
    this.store.tickets.reload();
    this.store.suggested.reload();
    void this.ticketCount.refresh();
  }
}
