// Research words for the in-app glossary: the Lab, robustness tests,
// factors, the screener, calendars and options research. Merged into
// `GLOSSARY` by glossary.ts, shown under their own heading on the glossary
// page. Same rules: one plain sentence (two at most), 140 characters or
// fewer, ending with a full stop.

import { msg } from '../i18n/translate';

export const RESEARCH_KEYS = [
  // The Lab
  'backtest',
  'lab_run',
  'robustness_tests',
  'lab_verdict',
  'trial_ledger',
  'objective',
  'tuning_share',
  'purged_folds',
  // Robustness tests with no figure of their own elsewhere
  'cpcv',
  'crisis',
  'event_study',
  'vs_random',
  'stress',
  'pool_correlation',
  'signal_ic',
  // Factors
  'factor',
  'tear_sheet',
  'icir',
  'quantile_buckets',
  'warm_up',
  // Screener and universes
  'screener',
  'point_in_time',
  'survivorship_bias',
  'dollar_volume',
  // Calendar and news
  'eps',
  'earnings_surprise',
  'ex_dividend',
  'sentiment_score',
  // Options research
  'implied_volatility',
  'delta',
  'gamma',
  'theta',
  'vega',
  'open_interest',
  'strike',
  'expiry',
  'atm_iv',
  'term_structure',
  'skew',
  'expected_move',
  'iv_rank',
  'iv_percentile',
  'payoff_chart',
  'value_before_expiry',
  'cost_to_open',
  'max_loss',
  'max_gain',
  'option_breakeven',
] as const;

export type ResearchKey = (typeof RESEARCH_KEYS)[number];

export const RESEARCH_GLOSSARY = {
  backtest: {
    term: msg('Backtest'),
    short: msg(
      'A replay of a strategy over past prices, costs included, to see what it would have done. A first look, not proof.',
    ),
    aliases: ['Backtests'],
  },
  lab_run: {
    term: msg('Lab run'),
    short: msg(
      'A search for good settings on part of the past, then robustness tests on the winner with data the search never saw.',
    ),
    aliases: ['Lab runs', 'Test a strategy'],
  },
  robustness_tests: {
    term: msg('Robustness tests'),
    short: msg(
      'Checks after a backtest, each asking whether the result could be luck or fitted to the past. Also called survival tests.',
    ),
    aliases: [
      'Robustness',
      'Robustness test',
      'Survival tests',
      'Survival test',
      'Full robustness tests',
    ],
  },
  lab_verdict: {
    term: msg('Lab verdict'),
    short: msg(
      'Passed only when every robustness test passed on the best settings. Settings tried are not tests passed.',
    ),
    aliases: ['Robustness verdict'],
  },
  trial_ledger: {
    term: msg('Lab history'),
    short: msg(
      'The record of every lab run and every setting it tried. The more tries, the stricter the tests get.',
    ),
    aliases: ['Ledger', 'Trial ledger'],
  },
  objective: {
    term: msg('Pick the best by'),
    short: msg('The score that decides which settings win the search, such as Sharpe or CAGR.'),
    aliases: ['Objective'],
  },
  tuning_share: {
    term: msg('Share used for tuning'),
    short: msg(
      'The part of the window the search learns from, such as 0.7. The rest is kept aside to test the winner.',
    ),
    aliases: ['Training share', 'Tuning share', 'train_ratio'],
  },
  purged_folds: {
    term: msg('Purged folds'),
    short: msg(
      'Slices of the past with the days next to each test slice dropped, so the search cannot peek at the test.',
    ),
    aliases: ['Purged fold', 'Purged CV'],
  },
  cpcv: {
    term: msg('Many splits (CPCV)'),
    short: msg(
      'Tests the strategy on many train and test splits it never saw, so one lucky split cannot carry it.',
    ),
    aliases: ['CPCV', 'Combinatorial purged CV', 'Many splits'],
  },
  crisis: {
    term: msg('Past crises'),
    short: msg(
      "Checks the strategy's drop in each past crash it has data for stays within 1.5 times the benchmark's.",
    ),
    aliases: ['Crisis periods', 'Crisis'],
  },
  event_study: {
    term: msg('After each signal'),
    short: msg(
      "Checks that prices really moved the right way after the strategy's entries, beyond their usual drift.",
    ),
    aliases: ['Event study'],
  },
  vs_random: {
    term: msg('Beats random data'),
    short: msg(
      'Runs the same search on random prices shaped like the real ones. The real result must beat what noise finds.',
    ),
    aliases: ['Versus random', 'Beats random entries'],
  },
  stress: {
    term: msg('Rough conditions'),
    short: msg(
      'Simulates many test periods. Even the bad ones must keep a Sharpe above -0.5 and drawdowns within the limit.',
    ),
    aliases: ['Stress', 'Stress test'],
  },
  pool_correlation: {
    term: msg('Adds something new'),
    short: msg("Checks the strategy's returns do not just copy the strategies already approved."),
    aliases: ['Pool correlation'],
  },
  signal_ic: {
    term: msg('Signal IC'),
    short: msg(
      "How well a strategy's scores ranked the moves that followed, measured as the IC. For information only.",
    ),
    aliases: ['Signal ranking (IC)', 'Signal ranking'],
  },
  factor: {
    term: msg('Factor'),
    short: msg(
      'A number per company per day that should rank the returns that follow, such as past return or cheapness.',
    ),
    aliases: ['Factors'],
  },
  tear_sheet: {
    term: msg('Tear sheet'),
    short: msg(
      'A one-page report of how a factor or strategy did, with its key figures and charts.',
    ),
    aliases: ['Tearsheet', 'Tear sheets'],
  },
  icir: {
    term: msg('ICIR'),
    short: msg(
      'The average IC divided by how much it swings. Above 0.5 means a steady signal, not a few lucky months.',
    ),
    aliases: ['IC IR'],
  },
  quantile_buckets: {
    term: msg('Buckets'),
    short: msg(
      'Groups of names split by factor value, lowest first. A good factor shows returns rising step by step.',
    ),
    aliases: ['Quantiles', 'Return per bucket'],
  },
  warm_up: {
    term: msg('Warm-up'),
    short: msg('How many bars of history a factor or strategy needs before its first value.'),
    aliases: ['Warmup'],
  },
  screener: {
    term: msg('Screener'),
    short: msg(
      'Finds instruments by price, trading volume and company numbers, on the data known on a date you pick.',
    ),
    aliases: ['Screen', 'Saved screen'],
  },
  point_in_time: {
    term: msg('Point in time'),
    short: msg(
      'Using only what was known on each past date, so a test never peeks at later prices or restated numbers.',
    ),
    aliases: ['Point-in-time'],
  },
  survivorship_bias: {
    term: msg('Survivorship bias'),
    short: msg(
      'Testing only on names that exist today, which leaves out the failures and makes the past look better.',
    ),
    aliases: ['Survivorship'],
  },
  dollar_volume: {
    term: msg('Daily dollar volume'),
    short: msg(
      'The average money traded in a name each day. Low values mean your trades move the price and cost more.',
    ),
    aliases: ['Dollar volume', 'Lowest daily dollar volume', 'Average daily traded value'],
  },
  eps: {
    term: msg('EPS'),
    short: msg("Earnings per share: the company's profit for the period divided by its shares."),
    aliases: ['EPS estimate', 'EPS actual', 'Earnings per share'],
  },
  earnings_surprise: {
    term: msg('Surprise'),
    short: msg(
      "How far the actual earnings per share came in above or below the analysts' estimate.",
    ),
    aliases: ['Earnings surprise'],
  },
  ex_dividend: {
    term: msg('Ex-dividend date'),
    short: msg(
      'The first day a buyer no longer gets the next dividend. The price often drops by about the dividend.',
    ),
    aliases: ['Ex-dividend', 'Ex date'],
  },
  sentiment_score: {
    term: msg('Sentiment score'),
    short: msg(
      "The data vendor's mood score for news about a ticker, from negative to positive. A rough guide, not a signal.",
    ),
    aliases: ['Sentiment', 'Mood'],
  },
  implied_volatility: {
    term: msg('Implied volatility (IV)'),
    short: msg(
      "How much movement an option's price expects over a year. Higher means pricier options.",
    ),
    aliases: ['IV', 'Call IV', 'Put IV', 'Implied volatility'],
  },
  delta: {
    term: msg('Delta'),
    short: msg(
      'How much the option price moves when the stock moves 1. Also a rough chance of ending in the money.',
    ),
    aliases: ['Call delta', 'Put delta'],
  },
  gamma: {
    term: msg('Gamma'),
    short: msg("How fast an option's delta changes as the stock moves."),
    aliases: ['Call gamma', 'Put gamma'],
  },
  theta: {
    term: msg('Theta'),
    short: msg('Money an option loses per share each day as time passes, all else equal.'),
    aliases: ['Call theta', 'Put theta'],
  },
  vega: {
    term: msg('Vega'),
    short: msg('Money an option gains or loses per share for one point of change in volatility.'),
    aliases: ['Call vega', 'Put vega'],
  },
  open_interest: {
    term: msg('Open interest'),
    short: msg(
      'How many option contracts are open. More open contracts usually mean easier trading.',
    ),
    aliases: ['OI', 'Call open interest', 'Put open interest'],
  },
  strike: {
    term: msg('Strike'),
    short: msg('The price at which an option lets you buy the stock (a call) or sell it (a put).'),
    aliases: ['Strike price'],
  },
  expiry: {
    term: msg('Expiry'),
    short: msg(
      'The last day an option exists. After it, the option is worth only what using it gives.',
    ),
    aliases: ['Expiry date', 'Expiration'],
  },
  atm_iv: {
    term: msg('At-the-money IV'),
    short: msg("The implied volatility of the option with the strike nearest today's price."),
    aliases: ['ATM IV', 'ATM volatility'],
  },
  term_structure: {
    term: msg('Term structure'),
    short: msg(
      'Implied volatility at the money for each expiry, nearest first. Rising means the market expects more movement later.',
    ),
    aliases: ['Volatility term structure'],
  },
  skew: {
    term: msg('Skew'),
    short: msg(
      'Implied volatility by strike for one expiry. Higher on low strikes means protection against a fall costs more.',
    ),
    aliases: ['Volatility skew', 'Volatility smile'],
  },
  expected_move: {
    term: msg('Expected move'),
    short: msg(
      "How far the stock may move by expiry, read from the price of the call plus the put nearest today's price. A rough guide.",
    ),
    aliases: ['Implied move'],
  },
  iv_rank: {
    term: msg('IV rank'),
    short: msg(
      "Where today's implied volatility sits between its low (0) and high (100) over the lookback. High means options are dear compared with their own past.",
    ),
    aliases: ['Implied volatility rank'],
  },
  iv_percentile: {
    term: msg('IV percentile'),
    short: msg(
      'The share of days in the lookback when implied volatility was lower than today. 80 means it was lower on 80 days in 100.',
    ),
    aliases: ['Implied volatility percentile'],
  },
  payoff_chart: {
    term: msg('Payoff chart'),
    short: msg(
      'What a position makes or loses at each stock price: at expiry, today, and on a day you pick.',
    ),
    aliases: ['Payoff diagram', 'Payoff at expiry'],
  },
  value_before_expiry: {
    term: msg('Value before expiry'),
    short: msg(
      "What the position would make or lose at each price before expiry, priced by the model at today's implied volatility.",
    ),
    aliases: ['Value today'],
  },
  cost_to_open: {
    term: msg('Cost to open'),
    short: msg(
      'Money paid to open the position (a debit) or received for it (a credit), before fees.',
    ),
    aliases: ['Opening cost'],
  },
  max_loss: {
    term: msg('Max loss'),
    short: msg('The most the position can lose by expiry. Unlimited means there is no cap.'),
    aliases: ['Maximum loss'],
  },
  max_gain: {
    term: msg('Max gain'),
    short: msg('The most the position can make by expiry. Unlimited means there is no cap.'),
    aliases: ['Maximum gain'],
  },
  option_breakeven: {
    term: msg('Breakeven price'),
    short: msg('The stock price at expiry where the position neither makes nor loses money.'),
    aliases: ['Breakevens', 'Breakeven at expiry'],
  },
} satisfies Record<ResearchKey, { term: string; short: string; aliases?: readonly string[] }>;
