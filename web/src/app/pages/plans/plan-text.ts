import type { PlanDateView, PlanTerms, PlanView } from '../../api/models';
import { formatDate, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

/** How often a plan is due, in words. */
export const CADENCE_WORDS: Record<PlanTerms['cadence'], string> = {
  weekly: msg('Every week'),
  monthly: msg('Every month'),
  quarterly: msg('Every three months'),
};

/** What happened on a date, in words. */
export const STATE_WORDS: Record<PlanDateView['state'], string> = {
  working: msg('Being worked'),
  bought: msg('Bought'),
  reminded: msg('List sent'),
  carried: msg('Money carried'),
  skipped: msg('Skipped'),
  missed: msg('Missed'),
};

/** A plan's name, or its amount and cadence when it has none. */
export function planTitle(plan: PlanView): string {
  return plan.terms.name || amountLine(plan.terms);
}

/** "€200.00 every month". */
export function amountLine(terms: PlanTerms): string {
  return `${formatMoney(terms.amount, { currency: terms.currency })} ${t(
    CADENCE_WORDS[terms.cadence],
  ).toLocaleLowerCase()}`;
}

/** What the plan puts its money into, in words. */
export function targetLine(terms: PlanTerms): string {
  const target = terms.target;
  if (target.kind === 'strategy') {
    return t('Money for {strategy} to invest', { strategy: target.strategy_id });
  }
  return Object.entries(target.weights)
    .map(([ticker, weight]) => `${ticker} ${Math.round(weight * 1000) / 10}%`)
    .join(', ');
}

/** Where the money is: paper on a simulated portfolio, or your own real money. */
export function moneyLine(plan: PlanView): string {
  return plan.money === 'paper'
    ? t('Paper money: the plan deposits and buys on a simulated portfolio. No real money moves.')
    : t('Real money: you buy at your own broker with your own money. Stonks never moves it.');
}

/** "Next: Wed 1 Apr 2026", or why there is none. */
export function nextLine(plan: PlanView): string {
  if (plan.status === 'ended') return t('Ended');
  if (plan.status === 'paused') return t('Paused');
  const next = plan.next;
  if (!next) return t('No next date');
  return next.skipped
    ? t('Next: {date}, skipped', { date: formatDate(next.due_date) })
    : t('Next: {date}', { date: formatDate(next.due_date) });
}
