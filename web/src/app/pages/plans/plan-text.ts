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

/**
 * The fixed sentences the server stores with a line or a date
 * (`stonks.plans.sizing`, `stonks.plans.runner`), marked for the catalogue.
 */
const REASONS: ReadonlySet<string> = new Set([
  msg("there is no price for it in the plan's currency"),
  msg('one share costs more than the money for it'),
  msg('it is already at or above its share of the mix'),
  msg('buying it too would cost more than the cost limit'),
  msg('the plan was paused'),
  msg('the portfolio is paused'),
  msg('the portfolio is archived'),
  msg('you skipped this date'),
  msg('a later date was worked, and two dates are never bought at once'),
  msg('the order was refused'),
  msg('nothing was bought, so the money is carried to the next date'),
]);

const LATE =
  /^Stonks was off for (\d+) trading days after the date, more than (\d+), so nothing was bought$/;
const NOT_STARTED =
  /^the date could not be worked for (\d+) trading days, more than (\d+), so nothing was bought$/;
const INVESTED = /^the money went in for (\S+) to invest at its next run$/;
const CARRIED = 'carried to the next date. ';

/** Why a line bought nothing or a date ended as it did, in the console language. */
export function reasonText(reason: string): string {
  if (REASONS.has(reason)) return t(reason);
  let m: RegExpExecArray | null;
  if ((m = LATE.exec(reason))) {
    return t(
      'Stonks was off for {n} trading days after the date, more than {max}, so nothing was bought',
      { n: m[1], max: m[2] },
    );
  }
  if ((m = NOT_STARTED.exec(reason))) {
    return t(
      'the date could not be worked for {n} trading days, more than {max}, so nothing was bought',
      { n: m[1], max: m[2] },
    );
  }
  if ((m = INVESTED.exec(reason))) {
    return t('the money went in for {strategy} to invest at its next run', { strategy: m[1] });
  }
  if (reason.startsWith(CARRIED)) {
    const lines = reason.slice(CARRIED.length).split('; ').map(carriedLine).join('; ');
    return t('carried to the next date. {lines}', { lines });
  }
  return reason;
}

/** "CSPX.LSE: one share costs more than the money for it". */
function carriedLine(line: string): string {
  const at = line.indexOf(': ');
  return at < 0 ? line : `${line.slice(0, at)}: ${reasonText(line.slice(at + 2))}`;
}
