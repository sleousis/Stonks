import type { BrokerInfo, GoLiveReport, StatusChangeRequest } from '../api/models';
import { ApiError, errorMessage } from '../core/http/api-error';
import type { ToastService } from '../core/notify/toast.service';
import { msg, t } from '../core/i18n/translate';
import { liveIn } from '../core/portfolio/portfolio-context.service';
import { LIFECYCLE, modeLabel } from './governance-labels';
import { isReadOnly } from './ui/portfolio-picker';
import { OVERRIDE_MIN_REASON } from './override-reason';
import type {
  StatusChangeDialog,
  StatusChangeOptions,
  StatusChangeTicket,
  TicketBook,
} from './ui/status-change-dialog';

/** The approval check refused the approval (the API answers 409). */
export function isGoLiveRefusal(err: unknown): err is ApiError {
  return err instanceof ApiError && err.status === 409;
}

/**
 * True when the system broker's own account is a real-money one. Whether real
 * money moves at all is `tradesRealMoney`: a portfolio can trade it through a
 * broker of its own.
 */
export function isRealMoneyBroker(broker: BrokerInfo): boolean {
  return broker.kind !== 'simulated' && !broker.paper;
}

/**
 * True when a trading run would send real-money orders: brass and LIVE only
 * then. The server answers (`trades_real_money`): its broker is live, or a
 * portfolio trades real money through its own. An answer it could not give
 * counts as real money.
 */
export function tradesRealMoney(broker: BrokerInfo): boolean {
  return broker.trades_real_money !== false || isRealMoneyBroker(broker);
}

/** The system broker's company name. The simulated broker has none. */
const BROKER_KINDS: Readonly<Record<Exclude<BrokerInfo['kind'], 'simulated'>, string>> = {
  alpaca: 'Alpaca',
  ibkr: 'Interactive Brokers',
};

/** "Simulated", "Alpaca" or "Interactive Brokers". */
export function brokerKindName(kind: BrokerInfo['kind']): string {
  return kind === 'simulated' ? t('Simulated') : BROKER_KINDS[kind];
}

/** The broker as a trader reads it on a ticket. */
export function brokerName(broker: BrokerInfo): string {
  if (broker.kind === 'simulated') return t('Simulated, paper money');
  const name = brokerKindName(broker.kind);
  return broker.paper ? t('{name} paper account', { name }) : t('{name} live account', { name });
}

/**
 * How many followers trade real money: the go-live report counts them. When
 * the report could not be read this is 0 only if the server says nothing
 * trades real money, else null: not known.
 */
function realBooks(report: GoLiveReport | null, broker: BrokerInfo | null): number | null {
  if (report) return report.real_money_books ?? 0;
  return broker && !tradesRealMoney(broker) ? 0 : null;
}

/** A follow as the subscriptions list returns it: only what the ticket reads. */
interface FollowRef {
  strategy_id: string;
  portfolio_id?: string | null;
  mode: string;
}

/** A portfolio as the portfolio list returns it: only what the ticket reads. */
interface BookRef {
  id: string;
  name: string;
  kind?: string;
  trading: string;
  is_default?: boolean;
  live_stage?: string | null;
}

/** The stages that trade real money, as the record counts them. */
const REAL_MONEY_STAGES: ReadonlySet<string> = new Set(['live_small', 'live_scale']);

/**
 * The caller's portfolios that trade `strategyId`, once each, real money
 * first: the strategy page draws each one's result next to its test, on
 * paper too (REQ-LEAD-GAP-2). Alerts-only follows and portfolios missing
 * from `books` are left out.
 */
export function recordBooks(
  strategyId: string,
  follows: readonly FollowRef[],
  books: readonly BookRef[],
): { id: string; name: string }[] {
  const trading = new Set(
    follows
      .filter((f) => f.strategy_id === strategyId && f.mode !== 'notify')
      .map((f) => f.portfolio_id),
  );
  const mine = books.filter((b) => trading.has(b.id));
  const real = (b: BookRef) => REAL_MONEY_STAGES.has(b.live_stage ?? '');
  return [...mine.filter(real), ...mine.filter((b) => !real(b))].map(({ id, name }) => ({
    id,
    name,
  }));
}

/**
 * One of the reader's own portfolios trades `strategyId` with real money: an
 * Approve each trade or Automatic follow that is on, in a portfolio that
 * trades live. A portfolio the list does not hold counts as live, so real
 * money of the reader's own is never hidden.
 */
export function tradesYourRealMoney(
  strategyId: string,
  follows: readonly (FollowRef & { enabled?: boolean })[],
  books: readonly BookRef[],
): boolean {
  return follows.some((f) => {
    if (f.strategy_id !== strategyId || f.enabled === false) return false;
    if (f.mode !== 'approve' && f.mode !== 'auto') return false;
    const book = books.find((b) => b.id === f.portfolio_id);
    return !book || book.trading === 'live';
  });
}

/**
 * The caller's portfolios that trade `strategyId` (alerts-only follows left
 * out), each with its PAPER or LIVE stamp and follow mode (STRAT-GATE-12).
 * A portfolio missing from `books` keeps a plain name and the LIVE stamp:
 * real money is never hidden behind a list that did not load (`liveIn`).
 */
export function followerBooks(
  strategyId: string,
  follows: readonly FollowRef[],
  books: readonly BookRef[],
): TicketBook[] {
  return follows
    .filter((f) => f.strategy_id === strategyId && f.portfolio_id && f.mode !== 'notify')
    .map((f) => {
      const p = books.find((b) => b.id === f.portfolio_id);
      return {
        name: p?.name ?? t('One of your portfolios'),
        mode: modeLabel(f.mode),
        live: liveIn(books, f.portfolio_id) ?? true,
        stage: p?.live_stage ?? null,
        readOnly: p ? isReadOnly(p) : false,
      };
    });
}

/**
 * Other people's portfolios that will trade the strategy, one line per follow
 * mode and stamp, from the go-live report. Counted, never named: nobody sees
 * another person's portfolios (API-AUTH-18).
 */
export function otherBooks(report: GoLiveReport | null): TicketBook[] {
  return (report?.other_follows ?? []).map((o) => ({
    name:
      o.portfolios === 1
        ? t('1 portfolio of someone else')
        : t('{count} portfolios of other people', { count: o.portfolios }),
    mode: modeLabel(o.mode),
    live: o.live,
  }));
}

/**
 * The go-live ticket (UX-03): the strategy, the portfolios that follow it
 * and the broker. `portfolios` null means the list could not be read, an
 * empty list means only the default portfolio follows it once live. Each
 * of your portfolios is listed with its own stamp and follow mode
 * (STRAT-GATE-12), and `others` adds the counted lines of everyone else's.
 * `realMoneyBooks` null means the followers could not be counted, which
 * reads as real money.
 */
export function goLiveTicket(
  name: string,
  portfolios: readonly TicketBook[] | null,
  broker: BrokerInfo | null,
  realMoneyBooks: number | null = 0,
  others: readonly TicketBook[] = [],
): StatusChangeTicket {
  return {
    kind: t('Approval ticket'),
    // A follower at a real-money stage trades real money through its own
    // broker, whatever the system broker is (the go-live report counts them).
    live: realMoneyBooks
      ? true
      : broker
        ? realMoneyBooks === null || isRealMoneyBroker(broker)
        : null,
    lines: [
      { label: t('Strategy'), value: name },
      ...(portfolios?.length
        ? []
        : [
            {
              label: t('Portfolios'),
              value: portfolios === null ? t('Could not be read') : t('The default portfolio'),
            },
          ]),
      { label: t('Broker'), value: broker ? brokerName(broker) : t('Could not be read') },
      // Approval subscribes the default portfolio on paper (accounts/default_book.py):
      // the side effect is said before the person confirms (ux-ease flow 5).
      { label: t('After approval'), value: t('Default follows it, Paper') },
      ...(realMoneyBooks === 0
        ? []
        : [
            {
              label: t('Real-money portfolios'),
              value: realMoneyBooks === null ? t('Could not be read') : String(realMoneyBooks),
            },
          ]),
    ],
    books: [...(portfolios ?? []), ...others],
  };
}

/**
 * One sentence on where the money is, built from the same broker as the
 * ticket's stamp (B2): PAPER never says real orders, LIVE always does.
 */
export function moneyLine(broker: BrokerInfo | null, realMoneyBooks: number | null = 0): string {
  if (realMoneyBooks) {
    return realMoneyBooks === 1
      ? t(
          'Real money: 1 portfolio that follows it is at a real-money stage and sends real orders to its broker from the next trading run.',
        )
      : t(
          'Real money: {count} portfolios that follow it are at a real-money stage and send real orders to their brokers from the next trading run.',
          { count: realMoneyBooks },
        );
  }
  if (!broker)
    return t('The broker could not be read. Check it on the Strategy review page first.');
  if (isRealMoneyBroker(broker))
    return t(
      'Real money: portfolios that follow it send real orders to your broker from the next trading run.',
    );
  if (realMoneyBooks === null) return approvalUnreadLine();
  return t(
    'Portfolios that follow it place paper orders from the next trading run. No real money moves.',
  );
}

/** What an approval says when nobody can tell whether real money moves. */
export function approvalUnreadLine(): string {
  return t(
    'Could not read whether a portfolio trades real money. Reload the page to check again, or treat this approval as real money.',
  );
}

/**
 * One sentence on halts in force that the approval meets (REQ-STRAT-XA-4):
 * approving never restarts trading. Empty when nothing is stopped.
 */
export function haltLine(report: GoLiveReport | null): string {
  const halts = report?.open_halts ?? [];
  if (!halts.length) return '';
  if (halts.some((h) => h.scope === 'global'))
    return t('Trading is stopped on every portfolio. Approving does not restart it.');
  return halts.length === 1
    ? t('Trading is stopped on a portfolio that follows it. Approving does not restart it.')
    : t('Trading is stopped on {count} portfolios that follow it. Approving does not restart it.', {
        count: halts.length,
      });
}

export interface PromotionSteps<T> {
  /** Strategy id. */
  id: string;
  /** The name shown to the trader (defaults to the id). */
  name?: string;
  dialog: StatusChangeDialog;
  toasts: ToastService;
  /** The go-live report shown before asking. */
  golive: () => Promise<GoLiveReport>;
  /** The go-live call, made silently: this flow reports its own errors. */
  promote: (body: StatusChangeRequest) => Promise<T>;
  /**
   * The broker, read once for the ticket (UX-03). Without it the dialog
   * shows no ticket (older callers).
   */
  broker?: () => Promise<BrokerInfo>;
  /** Your portfolios that follow the strategy, for the ticket (`followerBooks`). */
  followers?: () => Promise<TicketBook[]>;
  /** Wording for the first dialog. */
  title: string;
  message: string;
  confirmLabel: string;
  /**
   * Skip the normal dialog and ask for the override straight away (the
   * "Override..." on a strategy that is not ready, UX-23).
   */
  overrideFirst?: boolean;
  /** Called with `true` while a request runs. */
  busy?: (on: boolean) => void;
}

/**
 * Approve with the go-live check in front:
 * 1. load the go-live report, the broker and the followers, then show the
 *    ticket and the report with a reason field and a hold-to-confirm button
 *    (typing the name instead when real money moves);
 * 2. approve; on a 409 (gate refused) show the failing checks and offer an
 *    override that needs a reason of at least 20 characters and the typed
 *    word "override";
 * 3. approve again with `override: true`.
 * Resolves to the API's answer, or `null` when cancelled or failed (other
 * errors are toasted here).
 */
export async function promoteThroughGate<T>(steps: PromotionSteps<T>): Promise<T | null> {
  const { dialog, toasts } = steps;
  const name = steps.name ?? steps.id;
  let report: GoLiveReport | null = null;
  let note: string | null = null;
  let ticket: StatusChangeTicket | null = null;
  let broker: BrokerInfo | null = null;
  // The button goes off while the report loads and loses focus with it: the
  // dialog gives focus back to it (REQ-STRAT-UI-11).
  const active = document.activeElement;
  const returnTo = active instanceof HTMLElement && active !== document.body ? active : null;
  steps.busy?.(true);
  try {
    const [gate, brokerRead, followersRead] = await Promise.allSettled([
      steps.golive(),
      steps.broker?.() ?? Promise.resolve(null),
      steps.followers?.() ?? Promise.resolve(null),
    ]);
    if (gate.status === 'fulfilled') report = gate.value;
    else {
      note = t(
        'Could not run the approval check first ({error}). The server still applies it when you approve it.',
        { error: errorMessage(gate.reason) },
      );
    }
    if (steps.broker) {
      broker = brokerRead.status === 'fulfilled' ? brokerRead.value : null;
      const followers = followersRead.status === 'fulfilled' ? followersRead.value : null;
      ticket = goLiveTicket(
        name,
        steps.followers ? followers : [],
        broker,
        realBooks(report, broker),
        otherBooks(report),
      );
    }
  } finally {
    steps.busy?.(false);
  }
  // An answer nobody could read (live: null) asks for the typed name too.
  const realMoney = ticket !== null && ticket.live !== false;
  const money = moneyLine(broker, realBooks(report, broker));
  const halted = haltLine(report);
  const message = [steps.message, ticket ? money : '', halted].filter(Boolean).join(' ');

  let refusal: string | null = null;
  if (!steps.overrideFirst) {
    const body = await dialog.open({
      title: steps.title,
      message,
      confirmLabel: steps.confirmLabel,
      minReason: 1,
      reasonHint: t('Why now? Kept in the status history.'),
      hold: true,
      typedConfirmation: realMoney ? name : undefined,
      golive: report,
      goliveNote: note,
      ticket,
      returnTo,
    });
    if (!body) return null;

    steps.busy?.(true);
    try {
      return await steps.promote(body);
    } catch (err) {
      if (!isGoLiveRefusal(err)) {
        toasts.error(errorMessage(err), err instanceof ApiError ? err.title : undefined);
        return null;
      }
      refusal = err.message;
    } finally {
      steps.busy?.(false);
    }
  }

  const override = await dialog.open({
    title: steps.overrideFirst
      ? t('Approve {name} without passing the check?', { name })
      : t('The approval check refused {name}', { name }),
    message:
      `${refusal ? `${refusal} ` : ''}` +
      t('Approving anyway lets people follow it without the evidence the check asks for.') +
      ' ' +
      (ticket ? `${money} ` : '') +
      (halted ? `${halted} ` : '') +
      t('The override and your reason are recorded.'),
    confirmLabel: t('Override and approve'),
    // Red only when real money moves (B2): a paper override is a quiet choice.
    tone: realMoney ? 'danger' : 'default',
    minReason: OVERRIDE_MIN_REASON,
    typedConfirmation: 'override',
    override: true,
    golive: report,
    goliveNote: note,
    ticket,
    returnTo,
  });
  if (!override) return null;

  steps.busy?.(true);
  try {
    return await steps.promote(override);
  } catch (err) {
    toasts.error(errorMessage(err), err instanceof ApiError ? err.title : undefined);
    return null;
  } finally {
    steps.busy?.(false);
  }
}

/** What happens to positions when a strategy steps back: one plain line (UX-24). */
export const HELD_POSITIONS_LINE = msg('Positions it already holds are not closed.');

/**
 * The dialog for Back on trial (`pause`) and Retire (`stop`), shared by the
 * strategy page and Studio so both read the same (UX-24). Neither is red:
 * red belongs to the kill switch alone (M9).
 */
export function demoteOptions(action: 'pause' | 'stop', name: string): StatusChangeOptions {
  if (action === 'stop') {
    return {
      title: t('Retire {name}?', { name }),
      message: t(
        'It no longer decides from the next trading run: no orders for its followers and no test book. Positions it already holds are not closed. Its reports and history stay.',
      ),
      confirmLabel: t(LIFECYCLE.stop.label),
      minReason: 1,
    };
  }
  return {
    title: t('Put {name} back on trial?', { name }),
    message: t(
      'It stops trading for the people who follow it on Paper or above, and Alerts only goes on. Its test book keeps deciding on every run. Positions it already holds are not closed.',
    ),
    confirmLabel: t(LIFECYCLE.pause.label),
    minReason: 1,
  };
}
