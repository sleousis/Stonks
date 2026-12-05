import { Injectable, inject } from '@angular/core';

import { type TicketView, TicketsService } from '../../api/tickets.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ToastService } from '../../core/notify/toast.service';

/** "Buy AAPL.US", or "3 orders in Main" for a whole run. */
export function ticketsWhat(tickets: readonly TicketView[], portfolioName: string): string {
  return tickets.length === 1
    ? `${tickets[0].side === 'buy' ? 'Buy' : 'Sell'} ${tickets[0].ticker}`
    : `${tickets.length} orders in ${portfolioName}`;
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

  async approve(
    tickets: readonly TicketView[],
    portfolioName: string,
  ): Promise<TicketView[] | 'declined' | null> {
    const what = ticketsWhat(tickets, portfolioName);
    if (!(await this.stepUp.ensure(`Approve ${what}.`))) return 'declined';
    try {
      const done = await this.api.approve(tickets.map((t) => t.id));
      this.toasts.success(
        tickets.length === 1
          ? `${what} is approved. It goes to your broker before the open.`
          : `${what} are approved. They go to your broker before the open.`,
      );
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
      this.toasts.success(`${what} is rejected. Nothing goes to your broker for it.`);
      return done;
    } catch {
      return null;
    }
  }
}
