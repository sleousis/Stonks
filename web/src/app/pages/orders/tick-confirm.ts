import type { BrokerInfo, TickRequest } from '../../api/models';
import type { ConfirmOptions } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { isRealMoneyBroker } from '../../shared/governance';

/** "simulated", "alpaca paper" or "alpaca live": what the trader types to confirm. */
export function brokerLabel(broker: BrokerInfo): string {
  if (broker.kind === 'simulated') return 'simulated';
  return `${broker.kind} ${broker.paper ? 'paper' : 'live'}`;
}

/**
 * True when a trading run would send real-money orders. The server answers
 * (`trades_real_money`): its broker is live, or a portfolio trades real money
 * through its own. An answer it could not give counts as real money.
 */
export function isLiveBroker(broker: BrokerInfo): boolean {
  return broker.trades_real_money !== false || isRealMoneyBroker(broker);
}

/** One sentence on the portfolios that trade real money through their own broker, or ''. */
export function realMoneyBooksLine(broker: BrokerInfo): string {
  const n = broker.real_money_books;
  if (n === null)
    return t(
      'Could not read whether a portfolio trades real money. Reload the page to check again, or treat this run as real money.',
    );
  if (n === 0) return '';
  return n === 1
    ? t('1 portfolio at a real-money stage sends real orders through its own broker.')
    : t('{n} portfolios at a real-money stage send real orders through their own broker.', { n });
}

/** How many portfolios trade real money through their own broker, as a ticket line. */
export function realMoneyBooksRow(broker: BrokerInfo) {
  const n = broker.real_money_books;
  const label = t('Real-money portfolios');
  // Words, not a figure: they wrap inside the ticket.
  return n === null
    ? { label, value: t('Could not be read'), text: true }
    : { label, value: String(n) };
}

/**
 * What the confirm dialog asks before a trading run. A dry run only needs a
 * click. A paper run names the broker on a PAPER ticket and needs one click
 * too (F79). A real-money run needs the broker label typed out, so the
 * trader has read where real orders go before they go there. The runner and
 * the Schedule page show a real run as an order ticket (`tickTicket`).
 */
export function tickConfirmOptions(dryRun: boolean, broker: BrokerInfo | null): ConfirmOptions {
  if (dryRun) {
    return {
      title: t('Start a dry run?'),
      message: t(
        'Strategies decide and orders are sized, but nothing is sent to the broker and no fills are recorded.',
      ),
      confirmLabel: t('Start dry run'),
    };
  }
  if (!broker) throw new Error('Load the broker before a real trading run.');
  const label = brokerLabel(broker);
  const live = isLiveBroker(broker);
  const systemLive = isRealMoneyBroker(broker);
  const unknown = broker.trades_real_money === null;
  // B2: the words follow the same PAPER or LIVE answer as the stamp.
  const where = !live
    ? t(
        'A paper run: orders go to the {label} broker and are recorded in the ledger. No real money moves.',
        { label },
      )
    : systemLive
      ? `${t('Orders go to the {label} broker and trade real money.', { label })} ${realMoneyBooksLine(broker)}`.trim()
      : [
          t('Orders go to the {label} broker.', { label }),
          realMoneyBooksLine(broker),
          unknown ? '' : t('This run trades real money.'),
        ]
          .filter(Boolean)
          .join(' ');
  return {
    title: live
      ? t('Start a real-money trading run on the {label} broker?', { label })
      : t('Start a paper run on the {label} broker?', { label }),
    message: `${where} ${t('Strategies on trial are checked afterwards.')}`,
    confirmLabel: live ? t('Start trading run') : t('Start paper run'),
    tone: live ? 'danger' : 'default',
    // Typing is for real money only, so it keeps its weight (F79).
    ...(live ? { typedConfirmation: label } : {}),
  };
}

/**
 * A real trading run as an order ticket for `ConfirmService.confirm`: the
 * broker's PAPER or LIVE stamp, the broker, date and tickers as ticket
 * lines, and, for real money, the broker label typed to confirm.
 */
export function tickTicket(
  broker: BrokerInfo,
  form: { asOf: string; tickers: string },
  title = t('Trading run ticket'),
): ConfirmOptions {
  const options = tickConfirmOptions(false, broker);
  const request = tickRequest({ dryRun: false, ...form });
  return {
    ...options,
    title,
    cancelLabel: t('Keep editing'),
    ticket: {
      live: isLiveBroker(broker),
      lines: [
        { label: t('Broker'), value: brokerLabel(broker) },
        { label: t('As of'), value: request.as_of ?? t('Today') },
        { label: t('Tickers'), value: request.tickers?.join(', ') ?? t('All in the universe') },
        { label: t('Strategies'), value: t('Every approved strategy') },
        ...(broker.real_money_books === 0 ? [] : [realMoneyBooksRow(broker)]),
      ],
    },
  };
}

/** The reason a one-click paper run records. Not translated: the audit log is one language. */
export const STARTED_BY_HAND = 'Paper run started by hand in the console.';

/** Form values to the API body: blank fields are left to the server's defaults. */
export function tickRequest(form: { dryRun: boolean; asOf: string; tickers: string }): TickRequest {
  const tickers = form.tickers
    .split(/[\s,]+/)
    .map((s) => s.trim().toUpperCase())
    .filter(Boolean);
  return {
    dry_run: form.dryRun,
    as_of: form.asOf || null,
    tickers: tickers.length ? tickers : null,
  };
}
