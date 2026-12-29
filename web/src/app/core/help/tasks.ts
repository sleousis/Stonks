// Help task pages (REQ-UX-HELP-4): the jobs people come to Help for, each
// as a short page of steps at /help/tasks/<id>, next to the glossary. The
// steps use the console's own button and page names, and the words they
// rely on link to the glossary. Add a guide: one entry below, and its id in
// HELP_GUIDE_IDS (the compiler insists).

import { msg } from '../i18n/translate';
import type { GlossaryKey } from './glossary';

export const HELP_GUIDE_IDS = ['stop', 'approve', 'test', 'signals', 'live'] as const;
export type HelpGuideId = (typeof HELP_GUIDE_IDS)[number];

export interface HelpGuide {
  id: HelpGuideId;
  /** The task as people would say it. */
  title: string;
  /** One or two sentences: what the task does and what it never does. */
  summary: string;
  /** The steps in order, in the console's own words. */
  steps: readonly string[];
  /** Words the steps rely on, explained beside them from the glossary. */
  terms: readonly GlossaryKey[];
  /** The page that does it. */
  action: string;
  link: string;
  query?: Record<string, string>;
}

/** The path of one task page. */
export function helpTaskPath(id: HelpGuideId): string {
  return `/help/tasks/${id}`;
}

export const HELP_GUIDES: Record<HelpGuideId, HelpGuide> = {
  stop: {
    id: 'stop',
    title: msg('Stop trading at once'),
    summary: msg(
      'Stop new orders for one portfolio or all of yours. No position is sold, and nothing starts again until someone resumes.',
    ),
    steps: [
      msg('Tap Stop trading in the bar at the top of any page.'),
      msg('Under Stop for, pick one portfolio or all your portfolios.'),
      msg('Under What stops, keep All new orders, or pick Stop new buys only.'),
      msg('Say why in a few words and confirm. The bar turns red and says what stopped.'),
      msg(
        'If Stonks does not answer, stop at your broker, or send /kill to the Stonks bot in Telegram.',
      ),
      msg(
        'To start again, open Stop and resume, read why it stopped and resume. Real money asks you to confirm once more.',
      ),
    ],
    terms: ['kill_switch', 'buys_only', 'circuit_breaker'],
    action: msg('Open Stop and resume'),
    link: '/ops/halts',
  },
  approve: {
    id: 'approve',
    title: msg('Approve or reject a trade'),
    summary: msg(
      'A portfolio on Approve each trade asks you before every order. Nothing goes to the broker until you approve it.',
    ),
    steps: [
      msg('Open Orders, Approvals. The count on Orders shows how many tickets wait.'),
      msg('Read each ticket: what it buys or sells, how many, and at about what price.'),
      msg(
        'Approve it with the code from your authenticator app, or reject it. A rejected ticket places nothing.',
      ),
      msg('Approve before the open. A ticket not sent by its deadline expires and places nothing.'),
    ],
    terms: ['approve', 'waiting_for_you', 'trading_run'],
    action: msg('Open Approvals'),
    link: '/orders',
    query: { tab: 'approvals' },
  },
  test: {
    id: 'test',
    title: msg('Test an idea'),
    summary: msg(
      'See how a trading idea would have done on past prices before any money follows it. A test places no order.',
    ),
    steps: [
      msg('Open Build a strategy to start from a template, or pick a ready strategy in the Lab.'),
      msg(
        'In the Lab, under Test a strategy, pick the strategy, the tickers and the dates, then click Test it.',
      ),
      msg('The result starts with Held up or Did not hold up, then lists each test it ran.'),
      msg(
        'If it held up, click Put it on trial. Every trading day it then trades a test book with simulated money.',
      ),
    ],
    terms: ['strategy', 'draft', 'verdict', 'on_trial', 'test_book'],
    action: msg('Open the Lab'),
    link: '/lab',
  },
  signals: {
    id: 'signals',
    title: msg('Get signals without a broker'),
    summary: msg(
      'Follow a strategy in Alerts only. You get its signals on your phone and nothing trades, so you need no broker.',
    ),
    steps: [
      msg('Open a strategy. In the Follow panel choose Alerts only, then click Follow.'),
      msg('Open Notifications, Alert settings. Turn on alerts on this device, or link Telegram.'),
      msg('In Which alerts go where, keep Signals ticked for the places you want them.'),
      msg('Click Send a test notification to check that alerts reach you.'),
      msg('After each trading run, read the signals on Today, under the bell or on your phone.'),
    ],
    terms: ['signals_only', 'follow', 'signal', 'trading_run'],
    action: msg('Open Strategies'),
    link: '/strategies',
  },
  live: {
    id: 'live',
    title: msg('Trade with real money'),
    summary: msg(
      'Move a portfolio from paper to your broker one stage at a time. Each stage says what it checks, and the money is yours to decide.',
    ),
    steps: [
      msg('Follow the strategy on paper first, so the portfolio builds up paper days.'),
      msg(
        'Open Going live. It lists each step for your portfolio as Done, Not yet or Needs a broker.',
      ),
      msg('Link your broker in Broker connections.'),
      msg('Set the allocation: the most Stonks may hold in the account. Only you change it.'),
      msg('Move up one stage at a time: broker read-only, broker paper, then real money, small.'),
    ],
    terms: [
      'paper_trading',
      'portfolio_stage',
      'broker_read_only',
      'broker_paper',
      'real_money_small',
    ],
    action: msg('Open Going live'),
    link: '/going-live',
  },
};
