import type { TickerInput } from '../shared/ui/ticker-input/ticker-input';

/** How long a submit waits for typed tickers to be checked before it goes on anyway. */
const SETTLE_LIMIT_MS = 8000;
const SETTLE_STEP_MS = 40;

/**
 * Wait until the ticker fields have checked what was typed in them.
 *
 * Typing "AAPL" and pressing a form's submit button moves focus out of the
 * field, which adds the text as a ticker, but only after the server says what
 * it means. Without this wait the form validated first and said "Add a
 * ticker" for the one just typed. The field counts the codes it is checking
 * from the moment focus leaves it, so by the time the click reaches the form
 * the count is already up; this resolves once it is back to zero (and the
 * field has emitted the tickers), or after SETTLE_LIMIT_MS.
 *
 * Pages call it first thing in their submit handler. A field that is not on
 * screen (undefined) is skipped.
 */
export async function settleTickerFields(
  fields: readonly (TickerInput | undefined)[],
  wait: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<void> {
  const busy = () => fields.some((f) => f !== undefined && f.pendingChecks() > 0);
  for (let waited = 0; busy() && waited < SETTLE_LIMIT_MS; waited += SETTLE_STEP_MS) {
    await wait(SETTLE_STEP_MS);
  }
}
