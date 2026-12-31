import type { NoTradesView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { strategyDisplayName } from '../strategy-names';

/**
 * The sentence of each reason a backtest traded nothing, in the same
 * English as the API (stonks.backtest.no_trades), so it reads in Greek too.
 */
export const NO_TRADE_TEXTS: Readonly<Record<NoTradesView['code'], string>> = {
  not_fitted: msg(
    '{strategy} is a model that learns from data, and it was never fitted, so it holds nothing. Run it in the lab, which fits it on the training window, or backtest a version put on trial.',
  ),
  outside_universe: msg(
    "{strategy} trades only {tickers}, and none of them is in this backtest's universe. Backtest it on those tickers.",
  ),
  no_bars: msg(
    "There are no {interval} bars for {tickers} up to {end}, so {strategy} had nothing to read. Update their data, or set the strategy's interval to one the data holds.",
  ),
  short_history: msg(
    '{strategy} needs {required} bars of history, and the most any name had by {end} was {available}.',
  ),
  missing_data: msg('{strategy} reads the {table} table, and it holds no rows. Fill it first.'),
  no_earnings: msg(
    'The earnings calendar has no reports of these companies with an actual and an estimated EPS between {start} and {end}. Refresh the calendars first.',
  ),
  earnings_unranked: msg(
    'The earnings calendar has {reports} reports of these companies between {start} and {end}, and {ranked} of them could be ranked. A report needs {prior} earlier reports of its company and {peers} peer reports in the {peer_days} days before it.',
  ),
  no_signals: msg(
    '{strategy} gave no buy signal on any of the {days} days for the {names} stocks it was asked about.',
  ),
  no_orders: msg('{strategy} gave signals on {signal_days} days, but its rules placed no order.'),
  no_fills: msg(
    '{strategy} placed {orders} orders, and none of them filled. The bar after the order may have been missing or had no volume.',
  ),
};

/** Why a backtest traded nothing, in the console's language. */
export function noTradesText(view: NoTradesView): string {
  const text = NO_TRADE_TEXTS[view.code] as string | undefined;
  if (!text) return view.message;
  const strategy = view.params?.['strategy'];
  // The API names a strategy by its id (`rule_based`): say it in words.
  const params =
    typeof strategy === 'string'
      ? { ...view.params, strategy: strategyDisplayName(strategy) }
      : view.params;
  return t(text, params);
}
