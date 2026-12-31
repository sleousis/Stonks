import type { SubscriptionMode } from '../../api/subscriptions.service';
import type { Permission } from './permissions';

/**
 * Which permission a follow or a portfolio change needs, as the server
 * checks it (`stonks.app.subscriptions`, `stonks.app.portfolio`). Everyone
 * who signs up may follow for alerts, follow on Paper and open a paper
 * portfolio (`paper.manage`). What can reach a broker stays with traders.
 *
 * Every follow control and portfolio action asks here, so a page never shows
 * an action as closed that the server allows (U-02).
 */

/** To open a paper portfolio. */
export const OPEN_PAPER_PORTFOLIO: Permission = 'paper.manage';
/** To follow for alerts or on Paper, on a simulated portfolio or on none. */
export const FOLLOW_ON_PAPER: Permission = 'paper.manage';
/** To follow, or change a follow, that can reach a broker. */
export const FOLLOW_AT_BROKER: Permission = 'portfolio.trade';

/** The part of a portfolio the rule reads: `kind` is `simulated` or `broker`. */
export interface BookKind {
  kind?: string | null;
}

/** Rename, pause, archive, limit or share this portfolio. */
export function changePortfolioPermission(book: BookKind): Permission {
  return book.kind === 'broker' ? 'portfolio.manage' : 'paper.manage';
}

/**
 * Follow in `mode` in `book`. A follow without a portfolio has `book` null. A
 * portfolio the reader's list does not hold is `undefined`: it counts as a
 * broker's, so the console never offers more than it knows.
 */
export function followPermission(
  mode: SubscriptionMode,
  book: BookKind | null | undefined,
): Permission {
  if (mode === 'approve' || mode === 'auto') return FOLLOW_AT_BROKER;
  if (book === undefined || book?.kind === 'broker') return FOLLOW_AT_BROKER;
  return FOLLOW_ON_PAPER;
}
