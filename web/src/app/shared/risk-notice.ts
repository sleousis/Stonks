import { msg } from '../core/i18n/translate';

/** The current risk notice, readable signed in or not. */
export const RISK_NOTICE = '/legal/risk';

/**
 * What the risk notice says first, shown again in the first follow dialog and
 * when a portfolio first moves to real money (REQ-ACCT-REG-7). The words are
 * the opening sentences of `config/legal/risk.md`, and
 * `tests/unit/test_risk_notice.py` holds the two together.
 */
export const RISK_POINTS = [
  msg('Stonks is not a broker and not an adviser.'),
  msg('Signals and strategies are not advice.'),
  msg('Backtest and paper results are hypothetical.'),
  msg('Live trading can lose money.'),
] as const;
