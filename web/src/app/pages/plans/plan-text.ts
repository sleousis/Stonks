import type { PlanDateView, PlanDraftView, PlanTerms, PlanView } from '../../api/models';
import { formatDate, formatMoney, formatPercent, formatQuantity } from '../../core/format/format';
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

/** The three ways a plan acts (REQ-LEAD-PLAN-3), the careful one first. */
export type PlanActs = NonNullable<PlanTerms['acts']>;

export const ACTS: readonly { value: PlanActs; label: string; help: string }[] = [
  {
    value: 'remind',
    label: msg('Remind me'),
    help: msg('You get a list on each date, buy at your own broker and mark what you did.'),
  },
  {
    value: 'ask',
    label: msg('Ask me first'),
    help: msg('Stonks gets the list ready and buys nothing until you say yes.'),
  },
  {
    value: 'auto',
    label: msg('Automatic'),
    help: msg('Stonks buys on each date by itself, inside every limit of the portfolio.'),
  },
];

/** "Remind me", "Ask me first" or "Automatic". */
export function actsLabel(terms: PlanTerms): string {
  return t(ACTS.find((a) => a.value === (terms.acts ?? 'remind'))!.label);
}

/** Whose money a date uses, in one sentence. */
const MONEY_WORDS: Record<PlanView['next_book'], string> = {
  own: msg('Real money: you buy at your own broker with your own money. Stonks never moves it.'),
  paper: msg(
    'Paper money: the plan deposits and buys on a simulated portfolio. No real money moves.',
  ),
  broker_paper: msg(
    "Paper money: the orders go to your broker's paper account. No real money moves.",
  ),
  real: msg('Real money: the plan sends orders to your broker, through every check.'),
};

/** Where the money is: paper, or your own real money. */
export function moneyLine(plan: Pick<PlanView, 'next_book'>): string {
  return t(MONEY_WORDS[plan.next_book]);
}

/** A plan's money as the mode stamp takes it. */
export function stampStage(plan: Pick<PlanView, 'next_book'>): string | null {
  return plan.next_book === 'broker_paper' ? 'broker_paper' : null;
}

/** "1 share" or "2.5 shares". */
export function sharesText(n: number): string {
  return n === 1 ? t('1 share') : t('{n} shares', { n: formatQuantity(n) });
}

/** A draft's change in one sentence, against what the plan does now. */
export function draftChanges(now: PlanTerms, draft: PlanDraftView): string[] {
  if (draft.action !== 'change' || !draft.terms) {
    return [t(DRAFT_WORDS[draft.action])];
  }
  const next = draft.terms;
  const out: string[] = [];
  const say = (what: string, before: string, after: string) => {
    if (before !== after) out.push(t('{what}: {before} becomes {after}', { what, before, after }));
  };
  say(t('Amount and timing'), amountLine(now), amountLine(next));
  say(t('Buys'), targetLine(now), targetLine(next));
  say(t('Acts'), actsLabel(now), actsLabel(next));
  say(t('Where it buys'), whereLabel(now), whereLabel(next));
  say(t('Rebalance hint'), bandLabel(now), bandLabel(next));
  say(t('Name'), now.name ?? t('No name'), next.name ?? t('No name'));
  return out.length ? out : [t('The same terms as now.')];
}

const DRAFT_WORDS: Record<PlanDraftView['action'], string> = {
  change: msg('Change the plan'),
  pause: msg('Pause the plan'),
  resume: msg('Resume the plan'),
  skip: msg('Skip the next date'),
  end: msg('End the plan'),
};

/** Who wrote a draft, in the console's language. */
export function draftBy(draft: PlanDraftView): string {
  const known: Record<string, string> = {
    you: msg('Drafted by you'),
    'the assistant': msg('Drafted by the assistant'),
    'an API token': msg('Drafted by an API token'),
    Telegram: msg('Drafted in Telegram'),
  };
  return t(known[draft.created_by] ?? msg('Drafted outside the app'));
}

/** Where a plan that acts buys, in words. */
export function whereLabel(terms: PlanTerms): string {
  if (terms.broker_plan) return t("Your broker's own plan buys it");
  if ((terms.acts ?? 'remind') === 'remind') return t('By hand, at your own broker');
  return terms.book === 'broker' ? t('At your broker') : t('On paper');
}

function bandLabel(terms: PlanTerms): string {
  const n = bandPoints(terms);
  return n === 1 ? t('past 1 percentage point') : t('past {n} percentage points', { n });
}

/** The band as percentage points: 0.05 is 5. */
export function bandPoints(terms: PlanTerms): number {
  return Math.round((terms.drift_band ?? 0.05) * 1000) / 10;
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
  msg('the plan stopped buying it, and its money is kept'),
  msg('the plan was paused'),
  msg('the plan ended'),
  msg('the portfolio is archived'),
  msg('the portfolio is paused'),
  msg('you skipped this date'),
  msg('a later date was worked, and two dates are never bought at once'),
  msg('you said no to this date'),
  msg('you did not answer before the next date, so nothing was bought'),
  msg('the money is not at your broker yet'),
  msg('the money was not at your broker within 5 trading days, so nothing was bought'),
  msg("your broker did not say how much money is free in the plan's currency"),
  msg(
    "your broker did not say within 5 trading days how much money is free in the plan's currency, so nothing was bought",
  ),
  msg('your broker login has lapsed, so the date waits for you to approve it'),
  msg('the broker login was not approved within 5 trading days, so nothing was bought'),
  msg('Past prices, with splits and dividends counted in. The past does not say what comes next.'),
  msg('it merged into another company'),
  msg('it was taken off its exchange'),
  msg('the order was refused'),
  msg('nothing was bought, so the money is carried to the next date'),
]);

const LATE =
  /^Stonks was off for (\d+) trading days after the date, more than (\d+), so nothing was bought$/;
const NOT_STARTED =
  /^the date could not be worked for (\d+) trading days, more than (\d+), so nothing was bought$/;
const INVESTED = /^the money went in for (\S+) to invest at its next run$/;
/** Why a plan stopped buying a ticker (`stonks.app.plan_actions`), with its day. */
const GONE = /^(it merged into another company|it was taken off its exchange) on (\S+)$/;
const NO_PRICE_SINCE = /^it has had no price since (\S+)$/;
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
  if ((m = GONE.exec(reason))) {
    return t('{what} on {date}', { what: t(m[1]), date: formatDate(m[2]) });
  }
  if ((m = NO_PRICE_SINCE.exec(reason))) {
    return t('it has had no price since {date}', { date: formatDate(m[1]) });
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

const FUND_OLD = /^its list of holdings is from (\S+), too old$/;
const FUND_FEW = /^it holds (\d+) names that Stonks can see, fewer than (\d+)$/;
const FUND_LARGE =
  /^its largest part is ([\d.]+)% of the fund, above your limit of (\d+)% for one name$/;
const FUND_WORDS: ReadonlySet<string> = new Set([
  msg('Stonks cannot see what it holds'),
  msg('its list of holdings cannot be read'),
]);

/** Why a fund is not broad enough (`stonks.plans.whole_fund`), in the console language. */
export function fundProblem(problem: string): string {
  if (FUND_WORDS.has(problem)) return t(problem);
  let m: RegExpExecArray | null;
  if ((m = FUND_OLD.exec(problem))) {
    return t('its list of holdings is from {date}, too old', { date: formatDate(m[1]) });
  }
  if ((m = FUND_FEW.exec(problem))) {
    return t('it holds {n} names that Stonks can see, fewer than {need}', { n: m[1], need: m[2] });
  }
  if ((m = FUND_LARGE.exec(problem))) {
    return t('its largest part is {share} of the fund, above your limit of {cap} for one name', {
      share: formatPercent(Number(m[1]) / 100, { digits: 1 }),
      cap: formatPercent(Number(m[2]) / 100, { digits: 0 }),
    });
  }
  return problem;
}
