import type { FlowComparison, FlowNext, FlowResultView, FlowVerdict } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';

/**
 * The verdicts and next steps of a rule strategy's result, in the same
 * English as the API (stonks.app.flow_result), so they read in Greek too.
 */
export const VERDICT_TEXTS: Readonly<Record<FlowVerdict['code'], string>> = {
  no_trades: msg('It never traded, so there is nothing to judge.'),
  too_few: msg(
    'Too few trades to judge. Finished: {n}. Months tested: {months}. A fair answer needs at least {min_trades} trades over a year or more.',
  ),
  costs_off: msg('This test ran without trading costs, so it looks better than it would be.'),
  no_comparison: msg('There were no prices to compare it with holding the same stocks.'),
  worse_than_names: msg(
    'This made less than simply holding the same stocks. That is common for a first idea.',
  ),
  worse_than_market: msg(
    'This made less than simply holding {name}. That is common for a first idea.',
  ),
  within_luck: msg(
    'Better than holding, but {tries} rules with no skill would show one this good. This is probably luck.',
  ),
  beats_luck: msg(
    'Better than holding and better than luck would explain. Checks so far: {checks}. This is not proof.',
  ),
};

export const NEXT_TEXTS: Readonly<Record<FlowNext['code'], { step: string; reason: string }>> = {
  loosen: {
    step: msg('Loosen your strictest buy rule and test again.'),
    reason: msg('More trades give a fairer answer.'),
  },
  longer: {
    step: msg('Test a longer period.'),
    reason: msg('Less than a year says very little.'),
  },
  costs_on: {
    step: msg('Test again with costs on.'),
    reason: msg('Every real trade costs money.'),
  },
  prices: {
    step: msg('Pick stocks with prices on the first day.'),
    reason: msg('Without them nothing can be compared.'),
  },
  change_one: {
    step: msg('Change one thing and test again.'),
    reason: msg('With one change at a time you see what helped.'),
  },
  write_why: {
    step: msg('Write down why it should work, or stop here.'),
    reason: msg('A reason you can name is the best guard against luck.'),
  },
  new_idea: {
    step: msg('Stop here, or start a different idea.'),
    reason: msg('More versions of this one only make a lucky result likelier.'),
  },
  lab: {
    step: msg('Run the lab.'),
    reason: msg('Its robustness tests try to break the result.'),
  },
  trial: {
    step: msg('Put it on trial.'),
    reason: msg('Stonks then tests it on paper at every trading run, with no real money.'),
  },
  follow: {
    step: msg('Follow it.'),
    reason: msg('It is on trial, and its signals come to you when you follow it.'),
  },
};

/** What the button of each step says. */
export const NEXT_BUTTONS: Readonly<Record<FlowNext['code'], string>> = {
  loosen: msg('Change the rules'),
  longer: msg('Change the dates'),
  costs_on: msg('Turn costs on'),
  prices: msg('Change the tickers'),
  change_one: msg('Change the rules'),
  write_why: msg('Write the reason'),
  new_idea: msg('Back to drafts'),
  lab: msg('Go to the lab run'),
  trial: msg('Go to Put on trial'),
  follow: msg('Follow it'),
};

export function verdictText(v: FlowVerdict): string {
  const text = VERDICT_TEXTS[v.code] as string | undefined;
  return text ? t(text, v.params ?? {}) : v.message;
}

/** "Holding the same stocks", "Holding SPY.US". */
export function holdingName(c: FlowComparison): string {
  return c.kind === 'names' ? t('Holding the same stocks') : t('Holding {name}', { name: c.name });
}

/** Counts, tunable numbers and dates, one sentence each (REQ-FLOW-HONEST-5). */
export function honestLines(s: FlowResultView): { text: string; help: string }[] {
  const lines = [
    {
      text:
        s.n_checks === 1
          ? t('This strategy was checked 1 time so far.')
          : t('This strategy was checked {n} times so far.', { n: s.n_checks }),
      help: 'checks_so_far',
    },
    {
      text:
        s.tunable_numbers === 1
          ? t('1 number in its rules can be tuned.')
          : t('{n} numbers in its rules can be tuned.', { n: s.tunable_numbers }),
      help: 'tunable_numbers',
    },
  ];
  if (s.data_until)
    lines.push({
      text: t('The data goes up to {date}.', { date: s.data_until }),
      help: 'data_up_to',
    });
  return lines;
}
