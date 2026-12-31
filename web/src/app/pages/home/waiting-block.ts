import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { TickerName } from '../../shared/ticker/ticker-name';
import type { TicketView } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import { formatMoney, formatQuantity } from '../../core/format/format';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { TicketCountService } from '../../core/tickets/ticket-count.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { liveReads } from '../../shared/live-reads';
import { HaltNote } from '../../shared/ui/halt-note';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { SideTag } from '../../shared/ui/side-tag';
import { RejectSheet } from '../tickets/reject-sheet';
import { TicketActions, type TicketRun, ticketRuns, ticketsWhat } from '../tickets/ticket-actions';
import { HomeStore } from './home-store';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PermissionNote } from '../../shared/ui/permission-note';

/** Today lists this many tickets; the rest are on Approvals. */
export const WAITING_SHOWN = 3;

/** "2 orders wait for you", "1 order and 1 suggested order wait for you". */
export function waitingLine(tickets: number, suggested: number): string {
  const parts: string[] = [];
  if (tickets) parts.push(tickets === 1 ? t('1 order') : t('{n} orders', { n: tickets }));
  if (suggested) {
    parts.push(
      suggested === 1 ? t('1 suggested order') : t('{n} suggested orders', { n: suggested }),
    );
  }
  const what = parts.join(t(' and '));
  return tickets + suggested === 1
    ? t('{what} waits for you.', { what })
    : t('{what} wait for you.', { what });
}

/** A run as Today shows it: the whole run, and the rows that fit. */
interface ShownRun {
  run: TicketRun;
  rows: TicketView[];
}

/**
 * Every run Today lists, each with its head (portfolio, PAPER or LIVE,
 * Approve all), and at most `limit` ticket rows across them, so no run, and
 * no live run above all, hides below another. The rest of the rows are on
 * Approvals; the run ticket states each run's count and amount.
 */
export function shownRuns(runs: readonly TicketRun[], limit = WAITING_SHOWN): ShownRun[] {
  const out: ShownRun[] = [];
  let left = limit;
  for (const run of runs) {
    const rows = run.tickets.slice(0, Math.max(0, left));
    left -= rows.length;
    out.push({ run, rows });
  }
  return out;
}

/**
 * Waiting for you (F1, flow 2): the orders that wait for the trader's OK,
 * first on Today and only while something waits. Each run of several orders
 * has Approve all, which opens the same run ticket as Approvals (PAPER or
 * LIVE, count, amount, send by) and then the code. Each ticket has Approve
 * and Reject one tap away (Approve asks for a fresh code, Reject for a
 * reason); the rest and the assistant's suggested orders are one link away
 * on Approvals. Real money is brass: a live run's Approve all, a live
 * ticket's amount and its Approve. Viewers see what waits, with no buttons.
 */
@Component({
  selector: 'app-waiting-block',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TickerName,
    PermissionNote,
    TranslatePipe,
    RouterLink,
    SideTag,
    ModeStamp,
    RejectSheet,
    HaltNote,
  ],
  template: `
    @if (count() > 0) {
      <section class="waiting band" aria-labelledby="home-waiting">
        <header class="head">
          <h2 id="home-waiting">
            {{ 'Waiting for you' | t }} <span class="count-badge">{{ count() }}</span>
          </h2>
          <a class="text-link" routerLink="/orders/approvals">{{ 'Open Approvals' | t }}</a>
        </header>
        <p class="line">
          {{ line() }} {{ 'Nothing goes to your broker until you approve it.' | t }}
        </p>
        @for (r of runs(); track r.run.key) {
          <div class="run" [class.live]="r.run.live">
            <div class="run-head">
              <span class="run-name">
                <span class="name">{{ r.run.portfolioName }}</span>
                <app-mode-stamp size="sm" [live]="r.run.live" [stage]="r.run.stage" />
              </span>
              @if (canApprove() && r.run.tickets.length > 1) {
                <button
                  type="button"
                  class="btn btn-compact approve-all"
                  [class.btn-live]="r.run.live"
                  [class.btn-primary]="!r.run.live"
                  [disabled]="!!busy()"
                  (click)="approveAll(r.run)"
                >
                  {{ 'Approve all {n}' | t: { n: r.run.tickets.length }
                  }}<span class="visually-hidden">
                    {{ 'orders in {portfolio}' | t: { portfolio: r.run.portfolioName } }}</span
                  >
                </button>
              }
            </div>
            @if (r.run.portfolioId !== picked()) {
              <app-halt-note [portfolioId]="r.run.portfolioId" approvals />
            }
            @if (r.rows.length) {
              <ul class="tickets">
                @for (t of r.rows; track t.id) {
                  <li class="ticket-row" [class.live]="r.run.live">
                    <span class="order">
                      <app-side-tag [side]="t.side" />
                      <span class="num">{{ qty(t.quantity) }}</span>
                      <strong class="ticker">{{ t.ticker }}</strong>
                      <app-ticker-name [ticker]="t.ticker" inline />
                    </span>
                    <span class="about num" [class.brass]="r.run.live">
                      <span class="visually-hidden">{{ 'About' | t }} </span>{{ money(t) }}
                    </span>
                    @if (canApprove() || canReject()) {
                      <span class="actions">
                        @if (canReject()) {
                          <button
                            type="button"
                            class="btn btn-compact"
                            [disabled]="busy() === t.id || busy() === r.run.key"
                            (click)="reject(t, r.run)"
                          >
                            {{ 'Reject' | t }}<span class="visually-hidden"> {{ what(t) }}</span>
                          </button>
                        }
                        @if (canApprove()) {
                          <button
                            type="button"
                            class="btn btn-compact"
                            [class.btn-live]="r.run.live"
                            [class.btn-primary]="!r.run.live && r.run.tickets.length === 1"
                            [disabled]="busy() === t.id || busy() === r.run.key"
                            (click)="approve(t)"
                          >
                            {{ 'Approve' | t }}<span class="visually-hidden"> {{ what(t) }}</span>
                          </button>
                        }
                      </span>
                    }
                  </li>
                }
              </ul>
            }
            @if (r.run.portfolioId === picked() && pickedHalted()) {
              <p class="line held">
                {{ 'You can still approve. The orders wait and go out once trading resumes.' | t }}
              </p>
            }
          </div>
        }
        @if (more() > 0) {
          <a class="text-link more" routerLink="/orders/approvals">{{
            'See all {n} on Approvals' | t: { n: count() }
          }}</a>
        }
        <app-permission-note permission="orders.approve" [action]="approveAction" />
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
    .run {
      display: grid;
      min-width: 0;
    }
    /* A run: its portfolio and stamp, then Approve all on the right. */
    .run-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
      min-height: var(--row-h);
      padding-block: var(--space-2);
      border-top: 1px solid var(--accent-line);
    }
    .run-name {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .run-name .name {
      font-weight: var(--weight-semibold);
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
      .approve-all {
        flex: 1 1 100%;
        min-height: var(--touch-min);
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
      .approve-all,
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
  private readonly halts = inject(HaltStateService);
  /**
   * The portfolio Today is about. Its halt is said once, at the top of the
   * page, so its run only adds what that means for approving.
   */
  protected readonly picked = computed(() => this.portfolios.current()?.id ?? null);
  protected readonly pickedHalted = computed(() => {
    const id = this.picked();
    return !!id && !!this.halts.onPortfolio()(id);
  });
  private readonly rejectSheet = viewChild(RejectSheet);
  private readonly store = inject(HomeStore);

  constructor() {
    this.store.need('waiting');
    // An order decided elsewhere leaves within seconds (REQ-QUAL-LIFT-5).
    liveReads('tickets', () => [this.store.tickets]);
    liveReads('drafts', () => [this.store.suggested]);
    // The rail says PAPER or LIVE from the portfolio list, so a stale one is read again.
    effect(() => this.portfolios.checkStamps(this.waiting()));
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
  protected readonly runs = computed(() =>
    shownRuns(ticketRuns(this.waiting(), this.portfolios.options())),
  );
  private readonly rowCount = computed(() => this.runs().reduce((n, r) => n + r.rows.length, 0));
  protected readonly more = computed(() => this.count() - this.rowCount());
  protected readonly line = computed(() =>
    waitingLine(this.waiting().length, this.suggestedCount()),
  );
  protected readonly approveAction = msg('Approve or reject');
  protected readonly canApprove = computed(() => this.session.can('orders.approve'));
  protected readonly canReject = computed(() => this.session.can('portfolio.trade'));
  /** A ticket id or a run key with a decision in flight. */
  protected readonly busy = signal<string | null>(null);

  protected readonly qty = formatQuantity;
  protected readonly what = (t: TicketView) => ticketsWhat([t], t.portfolio_name);
  protected money(t: TicketView): string {
    return formatMoney(t.notional, { currency: t.currency });
  }

  /** The run ticket, one code, one call; the run leaves the block on the answer. */
  protected async approveAll(run: TicketRun): Promise<void> {
    if (this.busy()) return;
    this.busy.set(run.key);
    try {
      const done = await this.actions.approveRun(run);
      if (done === 'declined') return;
      if (done) this.drop(done.map((t) => t.id));
      this.decided();
    } finally {
      this.busy.set(null);
    }
  }

  protected async approve(t: TicketView): Promise<void> {
    if (this.busy()) return;
    this.busy.set(t.id);
    try {
      const done = await this.actions.approve([t], t.portfolio_name);
      if (done === 'declined') return;
      if (done) this.drop(done.map((x) => x.id));
      this.decided();
    } finally {
      this.busy.set(null);
    }
  }

  protected async reject(t: TicketView, run: TicketRun): Promise<void> {
    const sheet = this.rejectSheet();
    if (!sheet || this.busy()) return;
    const reason = await sheet.open(this.what(t), run.live);
    if (reason === null) return;
    this.busy.set(t.id);
    try {
      await this.actions.reject(t, reason);
      this.decided();
    } finally {
      this.busy.set(null);
    }
  }

  /** Take decided tickets off the block at once, before the next read. */
  private drop(ids: readonly string[]): void {
    const gone = new Set(ids);
    // A read that failed meanwhile has no list to change.
    if (!this.store.tickets.hasValue()) return;
    this.store.tickets.update((list) => (list ?? []).filter((t) => !gone.has(t.id)));
  }

  /** Read again, and keep the nav badge in step. */
  private decided(): void {
    this.store.tickets.reload();
    this.store.suggested.reload();
    void this.ticketCount.refresh();
  }
}
