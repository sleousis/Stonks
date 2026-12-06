import { Injectable, signal } from '@angular/core';

/** One line of an order ticket: a label and its value (shown in mono). */
export interface TicketLine {
  label: string;
  value: string;
  /** Free text someone typed (a reason): wraps in plain type instead of one mono line. */
  text?: boolean;
}

/**
 * Shows the confirmation as an order ticket, for actions that move money:
 * the lines in tabular mono, the side mark and PAPER or LIVE.
 */
export interface ConfirmTicket {
  /** The ticket's heading, "Order ticket" by default ("Kill switch"). */
  kind?: string;
  lines: readonly TicketLine[];
  /** `buy` or `sell`, shown with <app-side-tag>. */
  side?: string;
  /** Places or approves orders without one side (a whole run): live ones get the brass confirm too. */
  orders?: boolean;
  /** Real money (brass LIVE stamp) or simulated (grey PAPER). */
  live: boolean;
}

export interface ConfirmOptions {
  title: string;
  /** What will happen, in plain words. */
  message: string;
  /** The action's verb, e.g. "Promote", "Run tick". Never "OK". */
  confirmLabel: string;
  cancelLabel?: string;
  /** `danger` colours the confirm button red (retire, delete, live actions). */
  tone?: 'default' | 'danger';
  /**
   * When set, the trader must type this exact text to enable the confirm
   * button. Required for ticks and promotions.
   */
  typedConfirmation?: string;
  /** Show the request as an order ticket (money actions). */
  ticket?: ConfirmTicket;
}

export interface ConfirmRequest extends ConfirmOptions {
  resolve: (confirmed: boolean) => void;
}

/**
 * Every mutating action goes through `confirm()` first. Rendered by
 * <app-confirm-dialog> in the shell.
 *
 *   if (!(await this.confirm.confirm({ title: 'Retire momentum-v3?', ... }))) return;
 */
@Injectable({ providedIn: 'root' })
export class ConfirmService {
  private readonly current = signal<ConfirmRequest | null>(null);
  readonly request = this.current.asReadonly();

  confirm(options: ConfirmOptions): Promise<boolean> {
    // A second request cancels the first rather than stacking dialogs.
    this.current()?.resolve(false);
    return new Promise<boolean>((resolve) => {
      this.current.set({
        ...options,
        resolve: (confirmed) => {
          this.current.set(null);
          resolve(confirmed);
        },
      });
    });
  }
}
