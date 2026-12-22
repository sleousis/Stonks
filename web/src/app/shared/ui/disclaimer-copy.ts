import { msg } from '../../core/i18n/translate';

/**
 * The compliance copy deck: the only place the console words these lines
 * (REQ-QUAL-COMP-1, REQ-QUAL-COMP-2). The downloadable reports say `advice`
 * word for word (`src/stonks/reporting/html.py`), and a test holds the two
 * together.
 *
 * - `advice`: under every page that shows a strategy, signal, backtest or result.
 * - `paper`: beside a strategy's own trial results, which never come from real
 *   trades, even when its followers trade real money.
 */
export const DISCLAIMERS = {
  advice: msg(
    'Not financial advice. Past results do not predict future ones, and you can lose money. Backtest and paper results are simulated.',
  ),
  paper: msg('Trial results are simulated with paper money, not real trades.'),
} as const;

export type DisclaimerKind = keyof typeof DISCLAIMERS;
