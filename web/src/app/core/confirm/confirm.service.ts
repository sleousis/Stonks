import { Injectable, signal } from '@angular/core';

import { t } from '../i18n/translate';

/** One line of an order ticket: a label and its value (shown in mono). */
export interface TicketLine {
  label: string;
  value: string;
  /** Free text someone typed (a reason): wraps in plain type instead of one mono line. */
  text?: boolean;
  /** A tooltip on the value: the exchange's own time for a market time (REQ-UX-DS-7). */
  title?: string | null;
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
  /** What else to know before confirming, one plain sentence each, as a list. */
  points?: readonly string[];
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
  /**
   * Ask for a reason (kept in the audit log): the confirm stays off until
   * one the server takes is typed (`reason.ts`). `max` is for a route that
   * takes less. Use `confirmWithReason()` to read it back.
   */
  reason?: { label?: string; hint?: string; max?: number };
  /** A link under the message that opens in a new tab (the current risk notice). */
  link?: { label: string; href: string };
}

export interface ConfirmRequest extends ConfirmOptions {
  resolve: (confirmed: boolean, reason?: string) => void;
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
    return this.ask(options).then((answer) => answer !== null);
  }

  /** Like `confirm()` with a reason field: the reason typed, or null when cancelled. */
  confirmWithReason(options: ConfirmOptions): Promise<string | null> {
    return this.ask({ ...options, reason: options.reason ?? {} });
  }

  private ask(options: ConfirmOptions): Promise<string | null> {
    // A second request cancels the first rather than stacking dialogs.
    this.current()?.resolve(false);
    return new Promise<string | null>((resolve) => {
      this.current.set({
        ...translated(options),
        resolve: (confirmed, reason) => {
          this.current.set(null);
          resolve(confirmed ? (reason ?? '') : null);
        },
      });
    });
  }
}

/**
 * The dialog's words in the console language. Callers pass English marked
 * with msg() (or text already translated with t(), which passes through).
 * The typed confirmation stays as it is: the server checks those words.
 */
function translated(options: ConfirmOptions): ConfirmOptions {
  const { ticket, reason, points } = options;
  return {
    ...options,
    title: t(options.title),
    message: t(options.message),
    ...(points ? { points: points.map((point) => t(point)) } : {}),
    confirmLabel: t(options.confirmLabel),
    ...(options.cancelLabel ? { cancelLabel: t(options.cancelLabel) } : {}),
    ...(ticket
      ? {
          ticket: {
            ...ticket,
            ...(ticket.kind ? { kind: t(ticket.kind) } : {}),
            lines: ticket.lines.map((line) => ({ ...line, label: t(line.label) })),
          },
        }
      : {}),
    ...(reason
      ? {
          reason: {
            ...reason,
            ...(reason.label ? { label: t(reason.label) } : {}),
            ...(reason.hint ? { hint: t(reason.hint) } : {}),
          },
        }
      : {}),
  };
}
