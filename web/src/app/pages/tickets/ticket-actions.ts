import { Injectable, inject } from '@angular/core';

import type { PortfolioRef } from '../../api/portfolios.service';
import { type TicketView, TicketsService } from '../../api/tickets.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService, type TicketLine } from '../../core/confirm/confirm.service';
import { formatMoneyApart, marketDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { costsLine, totalCosts, totalTaxes } from '../../shared/ui/order-costs';
import { ToastService } from '../../core/notify/toast.service';
import { destinationWords } from './ticket-words';

/** The tickets of one portfolio and one trading run, approved together. */
export interface TicketRun {
  key: string;
  portfolioId: string;
  portfolioName: string;
  asOf: string;
  expiresAt: string;
  /** Real money, as the server stamped the tickets. It says yes when it cannot tell. */
  live: boolean;
  /** The portfolio's stage, for the stamp's words (BROKER PAPER). */
  stage: string | null;
  tickets: TicketView[];
}

/**
 * Waiting tickets as runs, one per portfolio and decision day, in the order
 * the tickets came. Approvals and Today's Waiting for you both group with this.
 * Paper or real money comes from the tickets: the portfolio list may be from
 * before a stage change.
 */
export function ticketRuns(
  tickets: readonly TicketView[],
  books: readonly PortfolioRef[],
): TicketRun[] {
  const byKey = new Map<string, TicketRun>();
  for (const t of tickets) {
    const key = `${t.portfolio_id}-${t.as_of}`;
    let run = byKey.get(key);
    if (!run) {
      const book = books.find((b) => b.id === t.portfolio_id);
      run = {
        key,
        portfolioId: t.portfolio_id,
        portfolioName: t.portfolio_name,
        asOf: t.as_of,
        expiresAt: t.expires_at,
        live: t.live,
        stage: book?.live_stage ?? null,
        tickets: [],
      };
      byKey.set(key, run);
    }
    run.live ||= t.live;
    run.tickets.push(t);
  }
  return [...byKey.values()];
}

/** What a run's orders come to: one amount per currency they trade in. */
export function runAmount(run: Pick<TicketRun, 'tickets'>): string {
  return formatMoneyApart(
    run.tickets.map((tk) => ({ amount: tk.notional ?? 0, currency: tk.currency })),
  );
}

/** The run's costs, per currency too; not known while one order's cost is not. */
function runCosts(run: Pick<TicketRun, 'tickets'>): TicketLine {
  const costs = run.tickets.map((tk) => tk.estimated_costs);
  const line = costsLine(totalCosts(costs), run.tickets[0]?.currency, totalTaxes(costs));
  const mixed = new Set(run.tickets.map((tk) => tk.currency)).size > 1;
  if (!mixed || totalCosts(costs) === null) return line;
  const amount = formatMoneyApart(
    run.tickets.map((tk) => ({ amount: tk.estimated_costs?.total ?? 0, currency: tk.currency })),
  );
  return { ...line, value: t('about {amount}', { amount }) };
}

/**
 * The reason an approval here records. Approving takes the order as the
 * strategy suggested it, and one waiting order approves in two taps
 * (REQ-UX-TODAY-3), so the console says that instead of asking for words.
 * Not translated: the audit log is one language.
 */
// check-i18n: not shown
export const APPROVED_AS_SUGGESTED = 'Approved in the console as the strategy suggested it.';

/** What approving a run does with its orders: every ticket of a run goes the same way. */
function runMessage(first: TicketView): string {
  if (first.sends_to === 'none') return destinationWords(first);
  return first.sends_to === 'broker_paper'
    ? t(
        "Each order goes to your broker's paper account in the window before the next open. No real money moves.",
      )
    : t(
        'Each order goes to your broker in the window before the next open. You can still stop trading from any page until then.',
      );
}

/** The toast after an approval: what was approved, and where it goes. */
function approvedText(tickets: readonly TicketView[], what: string): string {
  if (tickets.length === 1) {
    return `${t('{what} is approved.', { what })} ${destinationWords(tickets[0])}`;
  }
  const lead = t('{what} are approved.', { what });
  const to = tickets[0].sends_to;
  if (to === 'none') return `${lead} ${destinationWords(tickets[0])}`;
  return to === 'broker_paper'
    ? `${lead} ${t("They go to your broker's paper account before the open.")}`
    : `${lead} ${t('They go to your broker before the open.')}`;
}

/** "Buy AAPL.US", or "3 orders in Main" for a whole run. */
export function ticketsWhat(tickets: readonly TicketView[], portfolioName: string): string {
  if (tickets.length === 1) {
    return tickets[0].side === 'buy'
      ? t('Buy {ticker}', { ticker: tickets[0].ticker })
      : t('Sell {ticker}', { ticker: tickets[0].ticker });
  }
  return t('{n} orders in {portfolio}', { n: tickets.length, portfolio: portfolioName });
}

/**
 * Approve and reject order tickets, from Approvals and from Today's Waiting
 * for you block (F1): one code check, one call, one toast, the same words
 * everywhere. Approving asks for a fresh second factor first (one code
 * covers a whole run). Each returns the tickets as the server now has
 * them; null when the API refused (the error interceptor already said why,
 * read the list again), and approve gives 'declined' when no code was given.
 */
@Injectable({ providedIn: 'root' })
export class TicketActions {
  private readonly api = inject(TicketsService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly confirm = inject(ConfirmService);

  /**
   * Approve a whole run (roadmap 19.8): the run ticket first, with PAPER or
   * LIVE, the order count, the amount and the send-by time, then one code
   * and one call. Gives 'declined' when the ticket or the code prompt was
   * closed, so nothing was sent.
   */
  async approveRun(run: TicketRun): Promise<TicketView[] | 'declined' | null> {
    const n = run.tickets.length;
    const ok = await this.confirm.confirm({
      title:
        n === 1
          ? t('Approve 1 order in {portfolio}?', { portfolio: run.portfolioName })
          : t('Approve {n} orders in {portfolio}?', { n, portfolio: run.portfolioName }),
      message: runMessage(run.tickets[0]),
      confirmLabel: t('Approve {n}', { n }),
      cancelLabel: t('Not now'),
      ticket: {
        kind: t('Approve a trading run'),
        orders: true,
        live: run.live,
        lines: [
          { label: t('Portfolio'), value: run.portfolioName },
          { label: t('Orders'), value: String(n) },
          { label: t('About'), value: runAmount(run) },
          runCosts(run),
          {
            label: t('Send by'),
            value: marketDateTime(run.expiresAt, run.tickets[0]?.exchange_time_zone),
          },
        ],
      },
    });
    if (!ok) return 'declined';
    return this.approve(run.tickets, run.portfolioName);
  }

  async approve(
    tickets: readonly TicketView[],
    portfolioName: string,
  ): Promise<TicketView[] | 'declined' | null> {
    const what = ticketsWhat(tickets, portfolioName);
    if (!(await this.stepUp.ensure(t('Approve {what}.', { what })))) return 'declined';
    try {
      const done = await this.api.approve(
        tickets.map((ticket) => ticket.id),
        APPROVED_AS_SUGGESTED,
      );
      this.toasts.success(approvedText(tickets, what));
      return done.items;
    } catch {
      // The error interceptor showed the API's message (expired, decided).
      return null;
    }
  }

  async reject(ticket: TicketView, reason: string): Promise<TicketView | null> {
    const what = ticketsWhat([ticket], '');
    try {
      const done = await this.api.reject(ticket.id, reason);
      this.toasts.success(t('{what} is rejected. Nothing is sent for it.', { what }));
      return done;
    } catch {
      return null;
    }
  }
}
