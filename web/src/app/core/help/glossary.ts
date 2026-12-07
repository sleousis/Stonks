// Plain-English, one-line explanations of every figure and trading word the
// console shows. The single source for in-app help: <app-help-tip>, stat
// tiles and table headers look terms up here by key or by their visible
// label. Every tip links to the in-app glossary page (/help/glossary), built
// from this file.
//
// Add a metric: add a key to METRIC_KEYS (or a trading word to TRADING_KEYS),
// an entry below (the compiler insists), and any labels or API keys it
// appears under as `aliases`.

import { RESEARCH_GLOSSARY, RESEARCH_KEYS, type ResearchKey } from './research-glossary';

export { GLOSSARY_PATH, glossaryUrl } from './glossary-path';

export const METRIC_KEYS = [
  // Returns
  'total_return',
  'cagr',
  'equity',
  'volatility',
  // Risk-adjusted
  'sharpe',
  'deflated_sharpe',
  'probabilistic_sharpe',
  'sortino',
  'calmar',
  'information_ratio',
  // Losses and tail risk
  'drawdown',
  'max_drawdown',
  'var',
  'expected_shortfall',
  // Trades
  'profit_factor',
  'expectancy',
  'r_multiple',
  'win_rate',
  'trades',
  'turnover',
  'exposure',
  'slippage',
  'basis_points',
  'min_capital',
  // Benchmark-relative
  'alpha',
  'beta',
  'tracking_error',
  // Overfitting and validation
  'pbo',
  'min_trl',
  'p_value',
  'is_score',
  'oos_score',
  'best_score',
  'out_of_sample',
  'walk_forward',
  'period_stability',
  'perturbation',
  'drift',
  'psi',
  'runs_test',
  'permutation',
  // Added with Phase 9 (trade stats, benchmark, overfitting evidence)
  'ulcer_index',
  'drawdown_duration',
  'payoff_ratio',
  'holding_time',
  'cost_drag',
  'excess_cagr',
  'capture_ratio',
  'benchmark',
  'trials',
  'wfe',
  'mc_drawdown_band',
  'risk_of_ruin',
  'cost_stress',
  'break_even_costs',
  'plateau',
  'cross_instrument',
  'benchmark_relative',
  'embargo',
  'hypothesis',
  'premortem',
  'label_horizon',
  // Signal research
  'information_coefficient',
  // Live risk and portfolio insights
  'violation_ratio',
  'alpha_decay',
  'concentration',
  // Returns with deposits and withdrawals taken out
  'twr',
  'mwr',
] as const;

export type MetricKey = (typeof METRIC_KEYS)[number];

/**
 * The words a trader meets in the first hour (UX-42): the trading day, the
 * modes and the safety controls. Each says the system's own name too
 * ("also called ..."), so a trader and an operator mean the same thing.
 */
export const TRADING_KEYS = [
  'paper_trading',
  'live',
  'signals_only',
  'auto',
  'approve',
  'suggested_order',
  'signal_score',
  'kill_switch',
  'buys_only',
  'strategy_stop',
  'controls_review',
  'circuit_breaker',
  'daily_loss_limit',
  'live_caps',
  'large_order',
  'stop_point',
  'auto_demote',
  'retired_positions',
  'dry_run',
  'trading_run',
  'fill',
  'universe',
  'recovery_code',
  'passkey',
  'waiting_for_you',
  'job',
] as const;

export type TradingKey = (typeof TRADING_KEYS)[number];

/**
 * The product itself (F5): what a strategy, a follow and a portfolio are,
 * the three ladders of docs/design/vocabulary.md (a strategy's status, how
 * you follow it, your portfolio's stage), one set of words each, and the
 * pages and things a trader meets around them.
 */
export const PRODUCT_KEYS = [
  'strategy',
  'follow',
  'portfolio',
  'draft',
  'on_trial',
  'approved',
  'retired',
  'test_book',
  'go_live_check',
  'strategy_review',
  'trial_results',
  'verdict',
  'portfolio_stage',
  'simulated',
  'broker_read_only',
  'broker_paper',
  'real_money_small',
  'real_money_full',
  'strategy_part',
  'signal',
  'watchlist',
  'trade_costs',
  'dashboard',
  'people',
  'role',
] as const;

export type ProductKey = (typeof PRODUCT_KEYS)[number];

/**
 * The words of the money pages and alerts: exposure, tax lots, base
 * currency, price alerts and quiet hours. The strategy's part of a
 * portfolio is a product word, above.
 */
export const MONEY_KEYS = [
  'gross_exposure',
  'net_exposure',
  'beta_coverage',
  'base_currency',
  'lot',
  'fifo',
  'specific_lots',
  'cost_basis',
  'wash_sale',
  'long_term',
  'cash_flow',
  'price_alert',
  'quiet_hours',
] as const;

export type MoneyKey = (typeof MONEY_KEYS)[number];

/** The assistant's words (spec section 10, docs/design/vocabulary.md). */
export const ASSISTANT_KEYS = [
  'skill',
  'builtin_skill',
  'thinking',
  'queued',
  'answer_version',
  'research_only',
  'soak_period',
  'context',
  'not_run',
] as const;

export type AssistantKey = (typeof ASSISTANT_KEYS)[number];
export type GlossaryKey =
  MetricKey | TradingKey | ProductKey | MoneyKey | ResearchKey | AssistantKey;

/** Every key: product words, trading words, money words, figures, then research words. */
export const GLOSSARY_KEYS: readonly GlossaryKey[] = [
  ...PRODUCT_KEYS,
  ...TRADING_KEYS,
  ...MONEY_KEYS,
  ...ASSISTANT_KEYS,
  ...METRIC_KEYS,
  ...RESEARCH_KEYS,
];

/** The glossary page's sections, in order. */
export const GLOSSARY_GROUPS: readonly { title: string; keys: readonly GlossaryKey[] }[] = [
  { title: 'How Stonks works', keys: PRODUCT_KEYS },
  { title: 'Trading words', keys: TRADING_KEYS },
  { title: 'Your money and alerts', keys: MONEY_KEYS },
  { title: 'The assistant', keys: ASSISTANT_KEYS },
  { title: 'Figures', keys: METRIC_KEYS },
  { title: 'Research words', keys: RESEARCH_KEYS },
];

export interface GlossaryEntry {
  /** Display name, as a trader would say it. */
  term: string;
  /** One plain-English sentence (two at most). */
  short: string;
  /** Other labels or API keys this term appears under. Matched loosely. */
  aliases?: readonly string[];
  /** A worked example in numbers, shown on the glossary page. */
  example?: string;
}

export const GLOSSARY: Record<GlossaryKey, GlossaryEntry> = {
  // The assistant ------------------------------------------------------------
  skill: {
    term: 'Skill',
    short:
      'Saved instructions the assistant follows in a chat, picked with / or the Skill chip. It can limit which tools it uses.',
    aliases: ['My skills', 'Skills'],
  },
  builtin_skill: {
    term: 'Built-in skill',
    short:
      'A skill that comes with Stonks. You cannot edit it, but you can copy it to your skills and change the copy.',
    aliases: ['Built-in'],
  },
  thinking: {
    term: 'Thinking',
    short:
      'The model works through a question before it answers. Slower, often better on hard questions. You can read its notes.',
  },
  queued: {
    term: 'Queued',
    short:
      'A message you sent while an answer was still running. It goes when that answer ends; Esc moves it back to the box.',
  },
  answer_version: {
    term: 'Version',
    short:
      'Each time you edit a message or ask again, the chat keeps the old answer as an earlier version you can go back to.',
    aliases: ['Answer version', 'Earlier version'],
  },
  research_only: {
    term: 'Research only',
    short:
      'The assistant can read and research but cannot suggest orders, because of your role, a halt or a pause.',
  },
  soak_period: {
    term: 'Soak period',
    short:
      'The first weeks of the assistant, when it suggests orders for paper portfolios only. An admin ends it with a reason.',
    aliases: ['Chat drafts for live portfolios'],
  },
  context: {
    term: 'Context',
    short:
      "How much of the model's memory this chat fills. Near the limit, Summarize and continue keeps it going.",
    aliases: ['Context used'],
  },
  not_run: {
    term: 'Not run',
    short:
      'A tool the assistant planned but did not run, because you stopped it, said no, or a check refused it.',
  },
  // Trading words ------------------------------------------------------------
  paper_trading: {
    term: 'Paper',
    short:
      'A way to follow a strategy: it trades your paper portfolio with pretend money on real prices. No real money moves.',
    aliases: ['Paper trading', 'Paper mode', 'Paper portfolio', 'Paper days', 'Practice'],
  },
  live: {
    term: 'Real money',
    short:
      'Orders go to your broker and fill for real. Only a portfolio at a real-money stage trades real money. Also called live.',
    aliases: ['Live', 'Live trading'],
  },
  signals_only: {
    term: 'Alerts only',
    short:
      'A way to follow a strategy: you get an alert for each trade it wants and nothing trades. Also called notify.',
    aliases: ['Signals only', 'Notify', 'Signals only mode'],
  },
  auto: {
    term: 'Automatic',
    short:
      'A way to follow a strategy: its trades go to your broker without asking. It unlocks after enough paper days.',
    aliases: ['Auto', 'Auto mode'],
  },
  approve: {
    term: 'Approve each trade',
    short:
      'A way to follow a strategy: each trade waits for you as a ticket after the trading run. You approve it with a code before the open.',
    aliases: ['Approve mode', 'Approvals', 'Order ticket', 'Order tickets'],
  },
  suggested_order: {
    term: 'Suggested order',
    short:
      'An order the assistant proposed. It waits in Approvals and nothing is placed until you approve it with a code.',
    aliases: ['Suggested orders', 'Order draft', 'Order drafts'],
  },
  waiting_for_you: {
    term: 'Waiting for you',
    short:
      'Orders that wait for your approval before they go out. Approve all opens one ticket for every order of a trading run.',
    aliases: ['Approve all', 'Waiting for approval'],
  },
  signal_score: {
    term: 'Signal score',
    short:
      "The strategy's score for this ticker when it decided. Higher means a stronger case; the scale depends on the strategy.",
    aliases: ['Signal strength'],
  },
  kill_switch: {
    term: 'Stop trading',
    short:
      'Stops new orders at once, for one portfolio, all yours or everyone. No position is closed. Also called the kill switch or a halt.',
    aliases: [
      'Kill switch',
      'Halt',
      'Halts',
      'Other portfolio stopped',
      'Other portfolios stopped',
    ],
  },
  buys_only: {
    term: 'Stop new buys only',
    short:
      'A kill switch that stops new buys but lets sells and exits go out, so you can still leave positions.',
    aliases: ['Buys only', 'New buys'],
  },
  strategy_stop: {
    term: 'Stop this strategy',
    short:
      'Stops one strategy in your portfolios: it opens nothing new there, and its exits go on.',
    aliases: ['Stopped strategies', 'Strategy stop'],
  },
  controls_review: {
    term: 'Controls review',
    short:
      'A quarterly check of the risk limits, the halts that tripped and the Stop trading drill, signed off by an admin.',
    aliases: ['Stop trading drill'],
  },
  circuit_breaker: {
    term: 'Circuit breaker',
    short:
      'Halts trading by itself after a big weekly or monthly loss or a deep drawdown, until someone clears it.',
    aliases: ['Breaker', 'Drawdown breaker', 'Loss breaker'],
  },
  daily_loss_limit: {
    term: 'Daily loss limit',
    short:
      'Stops new buys for the rest of the day after a portfolio loses 3% since the last run. Sells still go out.',
    aliases: ['Daily loss', 'Day loss', 'One-day loss limit'],
  },
  live_caps: {
    term: 'Live caps',
    short:
      'Real-money limits: 5,000 per order, 25,000 a day and a price within 5%, in the portfolio currency. Yours can only be stricter.',
    aliases: ['Live cap', 'Price band', 'Order cap', 'Day cap'],
  },
  large_order: {
    term: 'Large order check',
    short:
      'An order above 10% of the portfolio, or 5 times your usual order, asks you to type its amount first.',
    aliases: ['Large order', 'Fat-finger check', 'Fat finger'],
  },
  stop_point: {
    term: 'Stop point',
    short:
      "The loss since approval at which a strategy counts as broken: 1.5 times its backtest's worst drop, or less.",
    aliases: ['Quit rule', 'Quit threshold'],
  },
  auto_demote: {
    term: 'Auto-demote',
    short:
      'A strategy past its stop point goes back to On trial by itself. On while someone follows it automatically with real money.',
    aliases: ['Auto demote'],
  },
  retired_positions: {
    term: 'A strategy you follow stopped',
    short:
      'A retired strategy leaves you a choice for what it holds: sell at the next run, or keep. Nothing is sold until you choose.',
    aliases: ['Sell at the next run', 'Keep them', 'Retired positions'],
  },
  dry_run: {
    term: 'Dry run',
    short:
      'A practice trading run: strategies decide and orders are sized, but nothing goes to the broker.',
    aliases: ['Dry-run', 'Rehearsal'],
  },
  trading_run: {
    term: 'Trading run',
    short:
      'The moment each day when strategies read prices, decide and send orders. Also called a tick.',
    aliases: ['Tick', 'Trading runs'],
  },
  job: {
    term: 'Job',
    short:
      'Work Stonks does in the background, such as a lab run, a data update, a backup or a trading run. The top bar shows the ones running now.',
    aliases: ['Jobs', 'Running jobs', 'Background job'],
  },
  fill: {
    term: 'Fill',
    short: 'An order that was carried out: the shares, price and time the broker traded.',
    aliases: ['Fills', 'Filled'],
  },
  universe: {
    term: 'Universe',
    short: 'The list of tickers a strategy may trade, such as an index or your own list.',
    aliases: ['Universes'],
  },
  recovery_code: {
    term: 'Recovery code',
    short:
      'A one-time code that signs you in if you lose your authenticator app. Keep them somewhere safe.',
    aliases: ['Recovery codes'],
  },
  passkey: {
    term: 'Passkey',
    short:
      'Your phone or security key confirming it is you, with your fingerprint, face or PIN, instead of typing a code.',
    aliases: ['Passkeys', 'Fingerprint', 'Phone biometrics'],
  },
  // How Stonks works -----------------------------------------------------------
  strategy: {
    term: 'Strategy',
    short: 'A set of rules that looks at prices after each close and decides what to buy and sell.',
    aliases: ['Strategies'],
  },
  follow: {
    term: 'Follow',
    short:
      'Linking a strategy to one of your portfolios: Alerts only, Paper, Approve each trade or Automatic. Also called a subscription.',
    aliases: ['Following', 'Follows', 'Subscription', 'Subscriptions', 'Follow mode'],
  },
  portfolio: {
    term: 'Portfolio',
    short:
      'Your cash and holdings in one place: a paper portfolio in Stonks or an account at your broker.',
    aliases: ['Portfolios'],
  },
  draft: {
    term: 'Draft',
    short: 'A strategy being built in the Studio. The system has not tested it yet.',
    aliases: ['Drafts', 'Strategy draft'],
  },
  on_trial: {
    term: 'On trial',
    short:
      'A strategy status: the system trades it on its own test book every run. Nobody can follow it for trades yet. Also called shadow.',
    aliases: ['Shadow', 'Trial', 'Put on trial', 'Back on trial'],
  },
  approved: {
    term: 'Approved',
    short:
      'A strategy status: it passed the approval check, so people can follow it. It does not mean real money. Also called active.',
    aliases: ['Active', 'Approve a strategy', 'Approved strategy'],
  },
  retired: {
    term: 'Retired',
    short:
      'A strategy status: it no longer decides anything. Its history stays, and positions it holds are not closed.',
    aliases: ['Retire'],
  },
  test_book: {
    term: 'Test book',
    short:
      "A strategy's own practice portfolio, run by the system while it is on trial. Also called a model book or shadow book.",
    aliases: ['Model book', 'Shadow book', 'Paper book', 'Test books'],
  },
  go_live_check: {
    term: 'Approval check',
    short:
      'The checks a strategy on trial must pass before it can be approved: enough days and trades, small drops, robustness tests.',
    aliases: ['Go-live check', 'Go-live', 'Go-live gate', 'Go-live checks', 'Approval checks'],
  },
  strategy_review: {
    term: 'Strategy review',
    short:
      'The admin page listing strategies on trial and whether each passes the approval check and is ready to approve.',
    aliases: ['Go-live review'],
  },
  trial_results: {
    term: 'Trial results',
    short: 'How strategies do on their own test books, next to your portfolio over the same days.',
  },
  verdict: {
    term: 'Verdict',
    short:
      'One plain answer per strategy: Worth following, Promising, needs more data, or Not good enough yet.',
    aliases: ['Worth following', 'Promising, needs more data', 'Not good enough yet'],
  },
  portfolio_stage: {
    term: 'Portfolio stage',
    short:
      'How far a portfolio is on the way to real money, from Simulated to Real money, full. Only the stage decides if real money moves.',
    aliases: ['Stage', 'Live stage'],
  },
  simulated: {
    term: 'Simulated',
    short:
      'A portfolio stage: Stonks fills orders itself. Nothing reaches a broker. No real money.',
    aliases: ['Simulated paper'],
  },
  broker_read_only: {
    term: 'Broker read-only',
    short:
      'A portfolio stage: Stonks reads your broker account (holdings, cash, prices) and checks it matches. No order is sent.',
    aliases: ['Read-only gateway'],
  },
  broker_paper: {
    term: 'Broker paper',
    short: "A portfolio stage: orders go to the broker's paper account. No real money.",
  },
  real_money_small: {
    term: 'Real money, small',
    short:
      'A portfolio stage: real money, with the allocation you set and tight caps on each order.',
    aliases: ['Live small', 'Live, small'],
  },
  real_money_full: {
    term: 'Real money, full',
    short: 'A portfolio stage: real money at your full allocation.',
    aliases: ['Live scaled', 'Live scale', 'Live, scaled'],
  },
  strategy_part: {
    term: "The strategy's part of your portfolio",
    short:
      'The part of your portfolio one followed strategy trades. Each part gets its own value and risk readings. Also called a sleeve.',
    aliases: [
      "Strategy's part",
      'Strategy parts',
      'Sleeve',
      'Sleeves',
      'Strategy sleeve',
      'Strategy sleeves',
    ],
  },
  signal: {
    term: 'Signal',
    short:
      'What a strategy wants after a close: buy, sell or hold a ticker, with how strongly it thinks so.',
    aliases: ['Signals'],
  },
  watchlist: {
    term: 'Watchlist',
    short: 'Your own list of tickers to keep an eye on. Today and the calendar can show only them.',
    aliases: ['Watchlists', 'Lists', 'My lists'],
  },
  dashboard: {
    term: 'Dashboard',
    short:
      "The admin's first page: system checks, the scheduler, data and halts in one place. Was called Overview and Health.",
    aliases: ['System overview'],
  },
  people: {
    term: 'People',
    short: 'The admin page for accounts: add a person, set their role, reset a password or a code.',
    aliases: ['Users', 'Add person'],
  },
  role: {
    term: 'Role',
    short:
      'What a person may do. Viewer sees everything and changes nothing; Trader trades their own portfolios; Admin does everything.',
    aliases: ['Roles', 'Viewer', 'Trader', 'Admin'],
  },
  trade_costs: {
    term: 'Trade costs',
    short:
      'What trading really cost: fees, the spread and how far the fill price moved from the decision price.',
    aliases: ['Trade cost', 'Shortfall'],
  },
  // Figures ------------------------------------------------------------------
  total_return: {
    term: 'Total return',
    short: 'How much the value grew or shrank over the whole period, as a percentage.',
    aliases: ['Return', 'final_return', 'Final return'],
  },
  cagr: {
    term: 'CAGR',
    short:
      'Compound annual growth rate: the steady yearly growth that would turn the start value into the end value.',
    aliases: ['Compound annual growth rate', 'cagr_oos', 'Annual return'],
  },
  equity: {
    term: 'Equity',
    short: 'Total value of the account: cash plus everything it holds at current prices.',
    aliases: ['Total value', 'Portfolio value'],
  },
  volatility: {
    term: 'Volatility',
    short: 'How much returns swing around their average, scaled to a year. Higher means bumpier.',
    aliases: ['Annualized volatility', 'Annualised volatility', 'vol'],
  },
  sharpe: {
    term: 'Sharpe ratio',
    short:
      'Return earned per unit of volatility, per year. Above 1 is good, above 2 is rare and worth doubting.',
    aliases: ['Sharpe', 'sharpe_ratio', 'sharpe_oos'],
  },
  deflated_sharpe: {
    term: 'Deflated Sharpe ratio',
    short:
      'The chance the Sharpe ratio is real skill after allowing for how many variants were tried. Near 1 is convincing.',
    aliases: ['Deflated Sharpe', 'DSR', 'dsr'],
  },
  probabilistic_sharpe: {
    term: 'Probabilistic Sharpe ratio',
    short:
      'The chance the true Sharpe ratio is above zero, given how long and how lopsided the record is.',
    aliases: [
      'Probabilistic Sharpe',
      'PSR',
      'psr',
      'psr0',
      'Default (PSR)',
      'Default: probability the Sharpe ratio is real',
    ],
  },
  sortino: {
    term: 'Sortino ratio',
    short: 'Like Sharpe, but only counts downside swings, so big up days are not penalised.',
    aliases: ['Sortino', 'sortino_ratio'],
  },
  calmar: {
    term: 'Calmar ratio',
    short: 'Yearly growth (CAGR) divided by the worst drawdown: growth earned per unit of pain.',
    aliases: ['Calmar', 'calmar_ratio'],
  },
  information_ratio: {
    term: 'Information ratio',
    short:
      'Extra return over the benchmark divided by tracking error: how consistently it beats the benchmark.',
    aliases: ['IR', 'Info ratio'],
  },
  drawdown: {
    term: 'Drawdown',
    short: 'How far value has fallen below its previous peak.',
    aliases: ['Current drawdown'],
  },
  max_drawdown: {
    term: 'Max drawdown',
    short:
      'The largest fall from a peak to a later low: the worst loss you would have sat through.',
    aliases: ['Maximum drawdown', 'MDD', 'Worst drawdown'],
  },
  var: {
    term: 'Value at risk (VaR)',
    short:
      'A loss that should be beaten only on the worst days; 95% VaR is exceeded about one day in twenty.',
    aliases: ['VaR', 'Value at risk', 'var_95', 'VaR 95%'],
  },
  expected_shortfall: {
    term: 'Expected shortfall (ES)',
    short: 'The average loss on the days that are worse than VaR. Also called CVaR.',
    aliases: ['ES', 'CVaR', 'Conditional VaR', 'es_95', 'cvar', 'ES 95%'],
  },
  profit_factor: {
    term: 'Profit factor',
    short:
      'Money made on winners divided by money lost on losers. Above 1 makes money; 1.5 is solid.',
  },
  expectancy: {
    term: 'Expectancy',
    short: 'The average profit or loss per trade, winners and losers together.',
    aliases: ['Avg trade', 'Average trade'],
  },
  r_multiple: {
    term: 'R',
    short:
      'The result in the risk you took to your first stop: +2R made twice what you risked, -1R lost what you risked.',
    aliases: ['R multiple', 'R-multiple'],
  },
  win_rate: {
    term: 'Win rate',
    short: 'Share of trades that made money. A low win rate can still pay if winners are big.',
    aliases: ['Hit rate', 'Win %'],
  },
  trades: {
    term: 'Trades',
    short:
      'Number of round trips (buy then sell). Few trades make every other figure less certain.',
    aliases: ['Trade count', 'n_trades', 'trade_count'],
  },
  turnover: {
    aliases: ['turnover_annual', 'Turnover per year'],
    term: 'Turnover',
    short: 'How much of the portfolio is bought and sold per year. More turnover means more costs.',
  },
  exposure: {
    term: 'Exposure',
    short: 'Share of the account invested rather than held as cash.',
    aliases: ['time_in_market'],
  },
  slippage: {
    term: 'Slippage',
    short: 'Paying a worse price than expected when an order fills.',
  },
  basis_points: {
    term: 'Basis point (bps)',
    short: 'One hundredth of a percent: 25 bps is 0.25%.',
    aliases: ['bps', 'Basis points'],
  },
  alpha: {
    term: 'Alpha',
    short: 'Return the market does not explain: what is left after accounting for beta.',
    aliases: ['Jensen alpha', 'alpha_annual', 'Alpha per year'],
  },
  beta: {
    term: 'Beta',
    short:
      'How much it moves with the benchmark: 1 moves in step, 0 ignores it, above 1 exaggerates it.',
  },
  tracking_error: {
    term: 'Tracking error',
    short: 'How far returns stray from the benchmark, scaled to a year.',
    aliases: ['TE'],
  },
  pbo: {
    term: 'Probability of backtest overfitting (PBO)',
    short:
      'The chance the best backtest variant does worse than average on new data. Lower is better; above 0.5 is a red flag.',
    aliases: ['PBO', 'Overfitting probability'],
  },
  min_trl: {
    term: 'Minimum track record length (MinTRL)',
    short: 'How long a record must run before its Sharpe ratio can be trusted.',
    aliases: ['MinTRL', 'Min track record', 'mintrl', 'min_track_record_length'],
  },
  p_value: {
    term: 'p-value',
    short:
      'The chance of a result this good from luck alone. Smaller is stronger evidence; under 0.05 is the usual bar.',
    aliases: ['p value', 'Max p-value', 'Chance it is luck, at most', 'Chance it is luck'],
  },
  is_score: {
    term: 'In-sample score',
    short:
      'The objective on the data the tuner used to pick parameters. Always looks better than reality.',
  },
  oos_score: {
    term: 'Out-of-sample score',
    short: 'The objective on data the tuner never saw: the honest number.',
  },
  best_score: {
    term: 'Best score',
    short: 'The best score the search found (for example Sharpe), before the robustness tests.',
  },
  out_of_sample: {
    term: 'Out of sample (OOS)',
    short:
      'Tested on data that was held back from tuning, to catch strategies that only fit the past.',
    aliases: ['OOS', 'oos', 'Out-of-sample'],
  },
  walk_forward: {
    term: 'Walk-forward',
    short: 'Tune on the past, test on the next slice, roll forward and repeat.',
    aliases: ['Walk forward'],
  },
  period_stability: {
    term: 'Period stability',
    short: 'Checks the strategy works in each sub-period, not just in one lucky stretch.',
  },
  perturbation: {
    term: 'Perturbation',
    short: 'Adds small noise to prices and parameters to see if the results hold.',
  },
  drift: {
    term: 'Drift',
    short: 'A change in how the data behaves between the training period and later ones.',
  },
  psi: {
    term: 'Population stability index (PSI)',
    short: 'How much a distribution shifted. Under 0.1 is stable; over 0.25 is a big shift.',
    aliases: ['PSI'],
  },
  runs_test: {
    term: 'Runs test',
    short: 'Checks whether wins and losses cluster together more than chance would.',
  },
  permutation: {
    term: 'Monte Carlo permutation test (MCPT)',
    short: 'Shuffles the price history many times and checks the real result beats most shuffles.',
    aliases: [
      'MCPT',
      'Monte Carlo permutation',
      'Permutation test',
      'Shuffles',
      'Number of reshuffles',
      'Reshuffles',
    ],
  },
  ulcer_index: {
    term: 'Ulcer index',
    short: 'Pain from drawdowns: how deep and how long value sat below its peak. Lower is calmer.',
    aliases: ['Ulcer', 'ulcer'],
  },
  drawdown_duration: {
    term: 'Drawdown duration',
    short: 'The longest stretch, in bars, spent below a previous peak before recovering.',
    aliases: ['Longest drawdown', 'max_dd_duration_bars', 'Max drawdown duration'],
  },
  payoff_ratio: {
    term: 'Payoff ratio',
    short: 'The average winning trade divided by the average losing trade.',
    aliases: ['Payoff', 'Win/loss ratio'],
  },
  holding_time: {
    term: 'Holding time',
    short: 'How many bars a trade stays open on average.',
    aliases: ['Avg holding time', 'avg_bars_held', 'Average holding time'],
  },
  cost_drag: {
    term: 'Cost drag',
    short: 'Return lost to fees, spread and market impact each year.',
    aliases: ['cost_drag_annual', 'Cost drag per year', 'Costs'],
  },
  min_capital: {
    term: 'Minimum capital',
    short:
      'The smallest account at which almost every buy is at least one whole share. Below it, orders get skipped or rounded away.',
    aliases: ['Skipped by whole shares', 'lot_skipped_share'],
  },
  excess_cagr: {
    term: 'Excess CAGR',
    short:
      "Yearly growth above the benchmark's. Positive means it beat simply holding the benchmark.",
    aliases: ['Excess return'],
  },
  capture_ratio: {
    term: 'Capture ratio',
    short:
      "Up capture: share of the benchmark's rises it caught. Down capture: share of its falls. Want high up, low down.",
    aliases: ['Up capture', 'Down capture', 'up_capture', 'down_capture', 'Capture'],
  },
  benchmark: {
    term: 'Benchmark',
    short:
      'What the result is compared with: an index such as SPY, the equal-weight universe (EW), or nothing.',
    aliases: ['Benchmark comparison'],
  },
  trials: {
    term: 'Settings tried',
    short:
      'How many settings the search tried. The more tried, the likelier a good score is luck, so it is always shown.',
    aliases: [
      'Trials',
      'n_trials',
      'n_trials_run',
      'n_trials_class',
      'trials_class',
      'Trials this run',
      'Trials of this class',
    ],
  },
  wfe: {
    term: 'Walk-forward efficiency (WFE)',
    short:
      'Out-of-sample result divided by in-sample result. Near 1 holds up; under 0.5 mostly fitted noise.',
    aliases: ['WFE', 'Walk-forward efficiency'],
  },
  mc_drawdown_band: {
    term: 'Monte Carlo drawdown band',
    short:
      "The drawdown range seen when the backtest's trades are reshuffled thousands of times; p95 is a bad but plausible case.",
    aliases: ['p95_max_dd', 'median_max_dd', 'MC drawdown', 'mc_trades', 'Monte Carlo trades'],
  },
  risk_of_ruin: {
    term: 'Risk of ruin',
    short: 'Share of reshuffled trade paths that hit the ruin drawdown (40% by default).',
    aliases: ['Ruin'],
  },
  cost_stress: {
    term: 'Cost stress',
    short: 'Re-runs the backtest at two and three times the costs to see if the edge survives.',
    aliases: ['Cost stress test'],
  },
  break_even_costs: {
    term: 'Break-even cost multiple',
    short: "How many times today's costs the strategy can pay before it stops making money.",
    aliases: ['break_even_multiple', 'Break even'],
  },
  plateau: {
    term: 'Plateau',
    short:
      'Checks that nearby parameter values also work, so the best result is a plateau, not a lone spike.',
    aliases: ['Parameter plateau'],
  },
  cross_instrument: {
    term: 'Cross-instrument',
    short:
      'Runs the same strategy on each ticker and on held-out ones; an edge should not live in one name.',
    aliases: ['Cross instrument'],
  },
  benchmark_relative: {
    term: 'Benchmark-relative test',
    short: 'Passes only if the strategy beats its benchmark on information ratio and excess CAGR.',
    aliases: ['Benchmark relative'],
  },
  embargo: {
    term: 'Embargo',
    short: 'Bars skipped between the tuning and testing windows so information cannot leak across.',
    aliases: ['Embargo bars', 'embargo_bars'],
  },
  hypothesis: {
    term: 'Hypothesis',
    short:
      'Why the strategy should make money and who loses it to you. Written before the first test.',
    aliases: ['Research hypothesis'],
  },
  premortem: {
    term: 'Premortem',
    short: 'How you expect the strategy to fail, written before it does, so you know when to stop.',
    aliases: ['Pre-mortem'],
  },
  label_horizon: {
    term: 'Horizon',
    short: "How many bars ahead the strategy's signal looks; the embargo is at least this long.",
    aliases: ['label_horizon_bars', 'Label horizon'],
  },
  information_coefficient: {
    term: 'Information coefficient (IC)',
    short:
      'How well a signal ranked the moves that followed, from -1 to 1. 0 means no skill, and a steady 0.05 is already useful.',
    aliases: ['IC', 'Mean IC', 'mean_ic', 'IC estimate'],
  },
  violation_ratio: {
    term: 'VaR violation ratio',
    short:
      'Days the loss beat VaR, divided by the days the model expected. Near 1 is right, and outside 0.5 to 1.5 the risk model is off.',
    aliases: ['Violation ratio', 'VaR misses', 'VaR misses against the model', 'Kupiec'],
  },
  alpha_decay: {
    term: 'Alpha decay',
    short:
      "A strategy's live information ratio has fallen well below its backtest, so its edge may be fading.",
    aliases: ['Decay', 'Decayed'],
  },
  concentration: {
    term: 'Concentration',
    short:
      'How much of the book sits in a few names. Effective holdings is how many equal positions it acts like.',
    aliases: ['Effective holdings', 'Largest holding', 'Top 5 weight'],
  },
  twr: {
    term: 'Time-weighted return',
    short:
      'How the investments did, with deposits and withdrawals taken out, so adding money is never profit.',
    aliases: ['TWR', 'Return (time-weighted)'],
    example:
      'You start with 10,000. It rises 10%, you add 10,000, then it falls 10%. The time-weighted return is about -1%: up 10%, then down 10%.',
  },
  mwr: {
    term: 'Money-weighted return',
    short:
      'The yearly rate your money earned, counting when you added or took it out. Also called XIRR.',
    aliases: ['MWR', 'XIRR', 'Money-weighted, per year'],
    example:
      'Same start: more of your money was in during the 10% fall than during the 10% rise, so the money-weighted return is worse than -1%.',
  },
  // Your money and alerts ----------------------------------------------------
  gross_exposure: {
    term: 'Gross exposure',
    short:
      'Long plus short positions as a share of value. 100% is fully invested; above 100% means borrowing or shorts.',
    example: 'Value 10,000 with 6,000 held long and 2,000 sold short: gross exposure is 80%.',
  },
  net_exposure: {
    term: 'Net exposure',
    short:
      'Long minus short positions as a share of value: which way the portfolio leans, and how far.',
    example: 'Value 10,000 with 6,000 held long and 2,000 sold short: net exposure is 40%.',
  },
  beta_coverage: {
    term: 'Beta coverage',
    short:
      'The share of your holdings with enough price history to measure beta. The rest is left out of it.',
  },
  base_currency: {
    term: 'Base currency',
    short:
      'The currency your portfolio is valued in. Profit and loss and the tax files use it too.',
  },
  lot: {
    term: 'Lot',
    short:
      'The shares one buy got you, with its own price and date. A sale closes one or more lots.',
    aliases: ['Lots', 'Tax lot', 'Open lots'],
  },
  fifo: {
    term: 'Oldest first (FIFO)',
    short: 'A sale closes the oldest shares first: first in, first out.',
    aliases: ['FIFO', 'First in, first out', 'Oldest first'],
  },
  specific_lots: {
    term: 'Specific lots',
    short:
      'You pick which earlier buys each sale closes. Shares you do not pick close oldest first.',
    aliases: ['Lot picks'],
  },
  cost_basis: {
    term: 'Cost basis',
    short: 'What a lot cost you, fees included. The gain is the sale price less the cost basis.',
  },
  wash_sale: {
    term: 'Wash sale',
    short:
      'A US rule: a loss is put off when you buy the same ticker within 30 days before or after the sale.',
    aliases: ['Wash sales', 'Wash sale adjustment'],
  },
  long_term: {
    term: 'Long term',
    short: 'A lot held more than one year before it is sold. Anything shorter is short term.',
    aliases: ['Short term', 'Holding period'],
  },
  cash_flow: {
    term: 'Cash flow',
    short:
      'Money you put in (a deposit) or took out (a withdrawal). Returns leave it out, so it is never profit.',
    aliases: ['Cash flows', 'Net deposits'],
  },
  price_alert: {
    term: 'Price alert',
    short:
      "A rule on a ticker's price. It checks each day's close after the evening data update, not live prices.",
    aliases: ['Price alerts'],
  },
  quiet_hours: {
    term: 'Quiet hours',
    short: 'Hours when alerts wait for a morning summary. Risk alerts always come through.',
  },
  ...RESEARCH_GLOSSARY,
};

export interface GlossaryMatch {
  key: GlossaryKey;
  entry: GlossaryEntry;
}

/** "Max drawdown", "max_drawdown" and "MAX-DRAWDOWN" all normalise to "maxdrawdown". */
function normalise(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9%]+/g, '');
}

const INDEX: ReadonlyMap<string, GlossaryKey> = (() => {
  const map = new Map<string, GlossaryKey>();
  for (const key of GLOSSARY_KEYS) {
    const entry = GLOSSARY[key];
    for (const name of [key, entry.term, ...(entry.aliases ?? [])]) {
      const norm = normalise(name);
      if (norm && !map.has(norm)) map.set(norm, key);
    }
  }
  return map;
})();

/** Look a term up by key, display name, visible label or API key. */
export function findGlossary(labelOrKey: string | null | undefined): GlossaryMatch | null {
  if (!labelOrKey) return null;
  const key = INDEX.get(normalise(labelOrKey));
  return key ? { key, entry: GLOSSARY[key] } : null;
}
