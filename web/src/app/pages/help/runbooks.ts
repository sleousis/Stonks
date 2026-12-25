import { msg } from '../../core/i18n/translate';

/** What to do when something stops: one section per kind of alert. */
export interface Runbook {
  /** The `#section` the alerts link to (`tests/unit/test_notify_deep_links.py`). */
  id: string;
  title: string;
  /** What Stonks already did on its own. */
  already: string;
  steps: readonly string[];
  /** The page where the person acts. */
  action: string;
  link: string;
  /** Where an admin acts instead: a page only admins can open. */
  admin?: { action: string; link: string };
}

/**
 * The runbooks an alert opens (REQ-EXEC-OPS-6), for the person it wakes up.
 * The server commands stay in docs/runbooks, for whoever runs the server.
 */
export const RUNBOOKS: readonly Runbook[] = [
  {
    id: 'broker-outage',
    title: msg('The broker cannot be reached'),
    already: msg(
      'No orders go out while the broker is away, and a missed day is never sent late. After two trading days Stonks also pauses automatic trading.',
    ),
    steps: [
      msg('Look at your phone. A login request from Interactive Brokers may be waiting for you.'),
      msg(
        'Check that nobody is signed in to the broker with the same username as Stonks. If so, sign that one out.',
      ),
      msg('Still away after 15 minutes? Ask the person who runs your server to restart the link.'),
      msg("To stop or cancel something right now, use the broker's own app."),
      msg('Once it is back, check your open orders, then turn automatic trading on again.'),
    ],
    action: msg('Real-money settings'),
    link: '/going-live',
    admin: { action: msg('See the broker link'), link: '/health' },
  },
  {
    id: 'gateway-login',
    title: msg('The weekly broker login'),
    already: msg(
      'Interactive Brokers ends the login once a week, on Sunday. Stonks asks for a new one by itself and sends no orders until you approve it.',
    ),
    steps: [
      msg('Open the IBKR Mobile app and approve the login request.'),
      msg('Missed it? Another request comes after a few minutes. Approve that one.'),
      msg(
        'No request at all, or the login is refused? Ask the person who runs your server to start the login again.',
      ),
    ],
    action: msg('Real-money settings'),
    link: '/going-live',
    admin: { action: msg('See the broker link'), link: '/health' },
  },
  {
    id: 'drift',
    title: msg('Stonks and the broker do not match'),
    already: msg(
      'New buys stop, buys that still wait at the broker are cancelled, and automatic trading pauses until the difference is settled. Nothing you hold is touched.',
    ),
    steps: [
      msg(
        'Open the report. Each line shows what Stonks expects, what the broker has and the likely cause.',
      ),
      msg(
        'A fill Stonks has not booked yet usually settles by itself at the next check. A stock split can take a day.',
      ),
      msg('If you traded by hand at the broker, reverse that trade there, or keep the stop on.'),
      msg("Nothing explains it? Leave the stop on and compare with the broker's own statement."),
      msg('Once the numbers match, clear the stop and write down what it was.'),
    ],
    action: msg('Open Stop and resume'),
    link: '/ops/halts',
    admin: { action: msg('Open the report'), link: '/health' },
  },
  {
    id: 'stuck-order',
    title: msg('An order is stuck or its outcome is unknown'),
    already: msg(
      "The portfolio sends nothing new while an order's outcome is unknown. Stonks never sends the same order twice.",
    ),
    steps: [
      msg('Wait for the next check. It asks the broker and settles most orders.'),
      msg('Still working after the close? Cancel it here, not at the broker.'),
      msg('Stonks cancelled it because its day was over? Place it again if you still want it.'),
      msg('Never place the same trade by hand while it is unknown. It may already be there.'),
      msg("If you are unsure, stop trading for that portfolio and look at the broker's app."),
    ],
    action: msg('See your orders'),
    link: '/orders',
  },
  {
    id: 'refused-order',
    title: msg('An order was refused or held'),
    already: msg(
      'A refused order is final, and the next trading run decides again. A held order goes out only if its price is back in range before the open.',
    ),
    steps: [
      msg('Open the order and read the reason.'),
      msg('Not enough cash? Add some, or give the portfolio less money to trade.'),
      msg('Not allowed to trade it? Ask the broker for that permission, or leave the stock out.'),
      msg('The same reason two days in a row? Set the strategy to alerts only until it is fixed.'),
    ],
    action: msg('See your orders'),
    link: '/orders',
  },
  {
    id: 'margin-call',
    title: msg('The account is close to a margin call'),
    already: msg(
      'Stonks opens nothing new and closes positions at the next run. The broker may sell before that, and it picks what.',
    ),
    steps: [
      msg("Open the broker's app and trust its numbers."),
      msg('Add cash, or close positions there, until the warning is gone.'),
      msg('Before you start again, give the portfolio less money to trade.'),
    ],
    action: msg('Real-money settings'),
    link: '/going-live',
  },
  {
    id: 'stop-trading',
    title: msg('Trading is stopped'),
    already: msg(
      'No new orders go out for what the stop covers. Nothing starts again until someone resumes.',
    ),
    steps: [
      msg('Read why it stopped and what it covers.'),
      msg('Check your holdings and your open orders.'),
      msg('Resume once the cause is gone. Stonks checks the broker first.'),
      msg('Practise this once a month, so you know the steps when it counts.'),
    ],
    action: msg('Open Stop and resume'),
    link: '/ops/halts',
  },
];

/** The one item an alert names, opened from its runbook section. */
export interface ItemLink {
  /** The runbook sections that offer it. */
  section: readonly string[];
  label: string;
  /** Router commands: the router encodes each segment once. */
  path: readonly string[];
  query: Record<string, string> | null;
}

/**
 * The page for the order, run, stop or portfolio an alert links with
 * (`?order=`, `?tick=`, `?halt=`, `?portfolio=`), or null when it names none.
 * Only these pages are ever opened: the link never carries a path of its own.
 */
export function itemLink(names: {
  order?: string;
  tick?: string;
  halt?: string;
  portfolio?: string;
}): ItemLink | null {
  if (names.order) {
    return {
      section: ['refused-order', 'stuck-order'],
      label: msg('Open this order'),
      path: ['/orders', names.order],
      query: null,
    };
  }
  if (names.tick) {
    return {
      section: ['refused-order'],
      label: msg('Open the refused orders'),
      path: ['/orders'],
      query: { tick: names.tick, status: 'not_filled' },
    };
  }
  if (names.halt) {
    return {
      section: ['drift', 'stop-trading'],
      label: msg('Open this stop'),
      path: ['/ops/halts'],
      query: { halt: names.halt },
    };
  }
  if (names.portfolio) {
    return {
      section: ['broker-outage', 'gateway-login'],
      label: msg('Open this portfolio'),
      path: ['/going-live'],
      query: { portfolio: names.portfolio },
    };
  }
  return null;
}
