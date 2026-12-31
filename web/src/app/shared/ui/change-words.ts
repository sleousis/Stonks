import type { AuditEntryView } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

/** Plain words for what changed on a portfolio, by recorded action. */
const ACTIONS: Readonly<Record<string, string>> = {
  'portfolio.create': msg('Portfolio opened'),
  'portfolio.rename': msg('Portfolio renamed'),
  'portfolio.status': msg('Portfolio opened or closed'),
  'portfolio.risk_policy': msg('Risk limits changed'),
  'subscription.create': msg('Strategy followed'),
  'subscription.mode': msg('How a strategy trades changed'),
  'subscription.enable': msg('Strategy turned on'),
  'subscription.disable': msg('Strategy turned off'),
  'strategy.newer_version': msg('Linked to its older version'),
  'strategy.newer_version_undone': msg('Link to its older version removed'),
  'subscription.auto_paused': msg('Strategy paused automatically'),
  'retirement_choice.ask': msg('Asked what to do with a retired strategy'),
  'retirement_choice.answer': msg('Chose what to do with a retired strategy'),
  'strategy_stop.engage': msg('Strategy stopped'),
  'strategy_stop.resume': msg('Strategy started again'),
  'kill_switch.engage': msg('Trading stopped'),
  'kill_switch.escalate': msg('Trading stopped more widely'),
  'kill_switch.resume': msg('Trading resumed'),
  'kill_switch.cancel_orders': msg('Open orders cancelled'),
  'risk_halt.clear': msg('Halt cleared'),
  'restore.halt': msg('Trading stopped after a restore'),
  'broker.fx_conversion': msg('Currency converted at the broker'),
  'broker.auction_fallback': msg('Order sent for the day instead of the open'),
  'engine_book.stop': msg('Intraday trading stopped'),
  'live.stage_promoted': msg('Moved up a live stage'),
  'live.stage_demoted': msg('Moved down a live stage'),
  'live.allocation_set': msg('Real-money amount set'),
  'live.account_profile_set': msg('Account rules set'),
  'options.approval_set': msg('Options level set'),
  'ticket.approve': msg('Order ticket approved'),
  'ticket.reject': msg('Order ticket rejected'),
  'order.place': msg('Order placed by hand'),
  'order.change': msg('Order changed'),
  'order.cancel': msg('Order cancelled'),
  'order.override.grant': msg('One order let through a limit'),
  'order.override.use': msg('The one-time exception was used'),
  'planner.confirm': msg('Rebalance confirmed'),
  'execution_algo.set': msg('How orders are sent changed'),
  'execution_algo.clear': msg('How orders are sent set back to normal'),
  'cash_flow.deposit': msg('Deposit recorded'),
  'cash_flow.withdrawal': msg('Withdrawal recorded'),
  'cash_flow.reversal': msg('Cash entry reversed'),
  'statement.import': msg('Statement imported'),
  'statement.undo': msg('Statement import undone'),
  'tax_settings.update': msg('Tax settings changed'),
  'tax_lot_picks.set': msg('Tax lots picked'),
  'journal.note.add': msg('Journal note added'),
  'journal.note.edit': msg('Journal note changed'),
  'connection.link': msg('Broker account linked'),
  'connection.import_env': msg('Broker account linked'),
};

/** "Portfolio renamed". An action with no words yet reads as its own name. */
export function changeLabel(action: string): string {
  const words = ACTIONS[action];
  if (words) return t(words);
  const plain = action.replace(/[._]+/g, ' ').trim();
  return plain.charAt(0).toUpperCase() + plain.slice(1);
}

/** The row's recorded details, or an empty object when they cannot be read. */
export function changeDetails(entry: Pick<AuditEntryView, 'details'>): Record<string, unknown> {
  try {
    const value: unknown = JSON.parse(entry.details || '{}');
    return value && typeof value === 'object' && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : {};
  } catch {
    return {};
  }
}

/** One value in words: a figure, a text or yes and no. Lists and objects are left out. */
function plain(value: unknown): string | null {
  if (typeof value === 'number') return formatNumber(value);
  if (typeof value === 'boolean') return value ? t('yes') : t('no');
  if (typeof value === 'string') return value.trim().replace(/_/g, ' ') || null;
  return null;
}

/** Recorded reasons that are codes of Stonks itself, in words. */
const REASONS: Readonly<Record<string, string>> = {
  default_book: msg('This portfolio follows every strategy that goes active.'),
};

/** Why, as it was typed or recorded; empty when no reason was given. */
export function changeReason(details: Record<string, unknown>): string {
  const reason = typeof details['reason'] === 'string' ? details['reason'].trim() : '';
  const words = REASONS[reason];
  return words ? t(words) : reason;
}

/** "Growth to Core", "Buy 10 AAPL.US": what changed, when the row says so. */
export function changeWhat(details: Record<string, unknown>): string {
  const from = plain(details['from'] ?? details['from_stage']);
  const to = plain(details['to'] ?? details['to_stage']);
  if (from && to) return t('{from} to {to}', { from, to });
  const ticker = plain(details['ticker']);
  const quantity = plain(details['quantity'] ?? details['max_quantity']);
  if (ticker && quantity) {
    const sell = details['side'] === 'sell';
    return sell
      ? t('Sell {quantity} {ticker}', { quantity, ticker })
      : t('Buy {quantity} {ticker}', { quantity, ticker });
  }
  return plain(details['name']) ?? ticker ?? '';
}
