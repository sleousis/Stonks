import type { TickRun } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';

/** Why a trading run failed, by the kind of error: plain words, never the raw text. */
const REASONS: Readonly<Record<string, string>> = {
  Interrupted: msg('Stonks stopped while it was working.'),
  EmptyUniverseError: msg('There were no tickers to look at.'),
  BackdatedTickError: msg('It was asked for a day that a later run already covered.'),
  FutureTickError: msg('It was asked for a day that has not come yet.'),
  TickTimeoutError: msg('It took too long and was stopped.'),
  LakeLocked: msg('The price data was busy.'),
  LakeUnavailableError: msg('The price data was busy.'),
  StateLockTimeout: msg('Stonks was busy saving something else.'),
};
const UNKNOWN_REASON = msg('Something went wrong inside Stonks.');
const ORDER_REASON = msg('At least one order could not be sent. Open the run to see which.');

interface BookResult {
  status?: string;
  error?: string | null;
  error_type?: string | null;
}

/** The reader's own portfolios in a run (the API leaves everyone else's out). */
function ownBooks(run: TickRun): BookResult[] {
  const books = run.summary?.['portfolios'];
  return books && typeof books === 'object' ? (Object.values(books) as BookResult[]) : [];
}

function errorReason(type: string | null | undefined): string {
  return t(REASONS[type ?? ''] ?? UNKNOWN_REASON);
}

/**
 * Why the last run failed or was only partly done, in one plain sentence
 * for everyone (REQ-UX-TODAY-11), or null for a run with no problem. When
 * the trouble was in portfolios that are not the reader's, it says theirs
 * was fine instead.
 */
export function runProblem(run: TickRun): string | null {
  if (run.status !== 'error' && run.status !== 'partial') return null;
  const s = run.summary;
  if (run.status === 'error' || s?.error) return errorReason(s?.error_type);
  const books = ownBooks(run);
  const failed = books.find((b) => b.status === 'error' || b.error);
  if (failed) return errorReason(failed.error_type);
  if (books.some((b) => b.status === 'partial')) return t(ORDER_REASON);
  // A run of one portfolio carries its figures at the top, for its owner only.
  if (!s?.['portfolios'] && (s?.orders_placed != null || s?.fills != null)) return t(ORDER_REASON);
  return t('Your portfolio was not affected.');
}
