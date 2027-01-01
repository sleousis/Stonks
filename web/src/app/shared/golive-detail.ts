import { SOURCE, activeLanguage } from '../core/i18n/language';
import { type MessageValues, msg, t } from '../core/i18n/translate';
import { toTraderWords } from './governance-labels';

/**
 * The server's line under an approval check (src/stonks/production/golive.py)
 * in the console language. The server writes English; each kind of line is
 * read for its figures and said again in words the catalogue has (U-21). A
 * line no rule knows shows as the server wrote it, so nothing goes missing.
 */
type Rule = readonly [RegExp, string, ((m: RegExpExecArray) => MessageValues)?];

/** Names of tests, costs or crises, each in the console language. */
function list(text: string): string {
  return text
    .split(/, | and /)
    .map((name) => t(name.trim()))
    .join(', ');
}

// Words that reach `list` from the server; the test names are marked with the tests.
export const DETAIL_WORDS: readonly string[] = [
  msg('the 2008 financial crisis'),
  msg('the 2011 euro debt crisis'),
  msg('the late 2018 sell-off'),
  msg('the 2020 COVID crash'),
  msg('the 2022 rate shock'),
  msg('the 2022 crypto collapse'),
  msg('a flat fee'),
  msg('a fee'),
  msg('a least fee per order'),
  msg('the spread'),
  msg('market impact'),
  msg('a broker commission'),
  msg('US regulatory fees'),
  msg('its paper trading results'),
  msg('its own part of the main portfolio'),
  msg("the main portfolio's results"),
];

const RULES: readonly Rule[] = [
  [/^.+, measured on (.+)$/, msg('Measured on {what}.'), (m) => ({ what: t(m[1]) })],
  [/, so it has no paper trading record$/, msg('It has no trial record.')],
  [
    /^(\d+) days? of paper trading, needs at least (\d+): the longer of (\d+) days and a (\d+) day minimum track record .*\(at most (\d+) days\)$/,
    msg(
      'Trial days: {n}. At least {need}: the longer of {min} days and the {record} days its backtest asks for, up to {cap}.',
    ),
    (m) => ({ n: m[1], need: m[2], min: m[3], record: m[4], cap: m[5] }),
  ],
  [
    /^(\d+) days? of paper trading, needs at least (\d+): .*\(at most (\d+) days\)$/,
    msg(
      'Trial days: {n}. At least {need}: its backtest asks for an endless record, so the most days apply, {cap}.',
    ),
    (m) => ({ n: m[1], need: m[2], cap: m[3] }),
  ],
  [
    /^(\d+) days? of paper trading, needs at least (\d+)$/,
    msg('Trial days: {n}. At least {need}.'),
    (m) => ({ n: m[1], need: m[2] }),
  ],
  [
    /^(\d+) days? of paper trading, cannot work out/,
    msg('Trial days: {n}. Its backtest does not say how many are needed.'),
    (m) => ({ n: m[1] }),
  ],
  [/^No paper trading results yet/, msg('No trial results yet.')],
  [
    /^Deepest fall (\S+?), limit (\S+?)$/,
    msg('Deepest fall {value}, limit {limit}.'),
    (m) => ({ value: m[1], limit: m[2] }),
  ],
  [
    /^Paper return (\S+?) vs backtest (\S+?) \(gap (\S+?), limit (\S+?)\)$/,
    msg('Trial return {value}, backtest {expected}. Gap {gap}, limit {limit}.'),
    (m) => ({ value: m[1], expected: m[2], gap: m[3], limit: m[4] }),
  ],
  [
    /^The out-of-sample backtest has no expected return/,
    msg('The out-of-sample backtest has no expected return to compare with.'),
  ],
  [/^Paper return unknown/, msg('Trial return unknown: the trial started from zero.')],
  [
    /^(\d+) paper trades? filled, needs at least (\d+)$/,
    msg('Filled trades: {n}. At least {need}.'),
    (m) => ({ n: m[1], need: m[2] }),
  ],
  [/^No robustness tests on record$/, msg('No robustness tests on record.')],
  [
    /^(\d+) of (\d+) robustness tests passed, failed: (.+)$/,
    msg('{n} of {total} robustness tests passed. Failed: {tests}.'),
    (m) => ({ n: m[1], total: m[2], tests: list(m[3]) }),
  ],
  [
    /^(\d+) of (\d+) robustness tests passed \(not required\)$/,
    msg('{n} of {total} robustness tests passed. They are not required.'),
    (m) => ({ n: m[1], total: m[2] }),
  ],
  [
    /^(\d+) of (\d+) robustness tests passed$/,
    msg('{n} of {total} robustness tests passed.'),
    (m) => ({ n: m[1], total: m[2] }),
  ],
  [
    /^No Monte Carlo test on record/,
    msg('No Monte Carlo test on record, so there is no band to compare with.'),
  ],
  [
    /^Paper drawdown (\S+?) vs Monte Carlo worst case (\S+?), paper return (\S+?) vs Monte Carlo floor (\S+?)$/,
    msg(
      'Trial drawdown {value}, Monte Carlo worst case {limit}. Trial return {ret}, Monte Carlo floor {floor}.',
    ),
    (m) => ({ value: m[1], limit: m[2], ret: m[3], floor: m[4] }),
  ],
  [
    /^Paper drawdown (\S+?) vs Monte Carlo worst case (\S+?), no Monte Carlo return floor/,
    msg(
      'Trial drawdown {value}, Monte Carlo worst case {limit}. No lowest return on record, so only the drawdown counts.',
    ),
    (m) => ({ value: m[1], limit: m[2] }),
  ],
  [
    /^Paper drawdown (\S+?) vs Monte Carlo worst case (\S+?), paper return unknown/,
    msg(
      'Trial drawdown {value}, Monte Carlo worst case {limit}. The trial return is unknown, so it cannot pass.',
    ),
    (m) => ({ value: m[1], limit: m[2] }),
  ],
  [
    /^No backtest drawdown on record/,
    msg('No backtest drawdown on record from the out-of-sample test.'),
  ],
  [
    /^Within the quit rule: paper drawdown (\S+?) vs limit (\S+)/,
    msg('Above its stop point: trial drawdown {value}, limit {limit}.'),
    (m) => ({ value: m[1], limit: m[2] }),
  ],
  [
    /^Quit rule tripped, stop paper trading: paper drawdown (\S+?) vs limit (\S+)/,
    msg('Stop point reached, end the trial: trial drawdown {value}, limit {limit}.'),
    (m) => ({ value: m[1], limit: m[2] }),
  ],
  [
    /^(\d+) of (\d+) tests of the [^,]+ on record, missing: ([^:;]+)$/,
    msg('{n} of {total} full robustness tests on record. Missing: {tests}.'),
    (m) => ({ n: m[1], total: m[2], tests: list(m[3]) }),
  ],
  [
    /^(\d+) of (\d+) tests of the [^,]+ on record$/,
    msg('{n} of {total} full robustness tests on record.'),
    (m) => ({ n: m[1], total: m[2] }),
  ],
  [
    /^No crisis test on record/,
    msg(
      'No crisis test on record, so it is not known whether the backtest went through a market crisis.',
    ),
  ],
  [
    /^Not seen through a market crisis/,
    msg(
      'Not seen through a market crisis: the price history reaches none, so this cannot be checked yet.',
    ),
  ],
  [
    /^Seen through \d+ market crisis periods? in its backtest: (.+)$/,
    msg('Its backtest went through: {list}.'),
    (m) => ({ list: list(m[1]) }),
  ],
  [/^No trading costs on record/, msg('No trading costs on record for the backtest.')],
  [/^The backtest paid (.+)$/, msg('The backtest paid: {list}.'), (m) => ({ list: list(m[1]) })],
  [/^The backtest ran with zero costs$/, msg('The backtest ran with zero costs.')],
  [/^No hypothesis written down$/, msg('No hypothesis written down.')],
  [
    /^Hypothesis of (\d+) characters?, needs at least (\d+)$/,
    msg('Hypothesis length in characters: {n}. At least {need}.'),
    (m) => ({ n: m[1], need: m[2] }),
  ],
  [
    /^(\d+) backtest trades? in the .+, needs at least (\d+)$/,
    msg('Trades in the backtest: {n}. At least {need}.'),
    (m) => ({ n: m[1], need: m[2] }),
  ],
  [/^No backtest trade count on record$/, msg('No backtest trade count on record.')],
  [/^No cost stress test on record$/, msg('No cost stress test on record.')],
  [
    /^Tested without borrow costs/,
    msg('Tested without borrow costs: the test data had no short trades.'),
  ],
  [
    /^Borrow fee (\S+) a year, sharpe (\S+) at triple the fee$/i,
    msg('Borrow fee {fee} a year, Sharpe {sharpe} at triple the fee.'),
    (m) => ({ fee: m[1], sharpe: m[2] }),
  ],
  [
    /^Borrow fee (\S+) a year is below (\S+), sharpe (\S+) at triple the borrow fee is not above zero$/i,
    msg(
      'The borrow fee of {fee} a year is below {limit}, and Sharpe {sharpe} at triple the fee is not above zero.',
    ),
    (m) => ({ fee: m[1], limit: m[2], sharpe: m[3] }),
  ],
  [
    /^Borrow fee (\S+) a year is below (\S+)$/i,
    msg('The borrow fee of {fee} a year is below {limit}.'),
    (m) => ({ fee: m[1], limit: m[2] }),
  ],
  [
    /^Sharpe (\S+) at triple the borrow fee is not above zero$/i,
    msg('Sharpe {sharpe} at triple the borrow fee is not above zero.'),
    (m) => ({ sharpe: m[1] }),
  ],
];

/** One approval check's line, in the words and the language people read. */
export function goliveDetail(raw: string): string {
  if (activeLanguage() === SOURCE) return toTraderWords(raw);
  for (const [pattern, text, values] of RULES) {
    const m = pattern.exec(raw);
    if (m) return t(text, values?.(m));
  }
  return toTraderWords(raw);
}
