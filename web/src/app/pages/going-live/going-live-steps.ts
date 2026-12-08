import type {
  AccountProfileView,
  ConnectionView,
  GateReportView,
  GatewayHealthView,
  LiveAllocationView,
  LiveRulesView,
  LiveStageView,
  ProviderView,
  SubscriptionView,
} from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { formatDate, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { atBroker, checkLabel, stageWords } from '../../shared/live-stages';

/**
 * Done, still yours to do, waiting for your admin, waiting on an earlier
 * step, or locked until a broker is linked. `checking` while its facts load.
 */
export type StepState = 'done' | 'todo' | 'admin' | 'blocked' | 'locked' | 'checking';

export interface StepLink {
  label: string;
  /** Router path segments. */
  path: string;
  fragment?: string;
  query?: Record<string, string>;
}

export interface GoingLiveStep {
  key:
    'gateway' | 'broker' | 'stage' | 'allocation' | 'profile' | 'safeguards' | 'preview' | 'mode';
  title: string;
  state: StepState;
  /** One plain sentence: what is true now, or what to do. */
  detail: string;
  link: StepLink | null;
}

/** What the checklist knows about one portfolio. `undefined`: still loading. */
export interface GoingLiveFacts {
  portfolio: PortfolioRef;
  isAdmin: boolean;
  gateways: GatewayHealthView | undefined;
  connections: readonly ConnectionView[] | undefined;
  providers: readonly ProviderView[] | undefined;
  stage: LiveStageView | undefined;
  report: GateReportView | undefined;
  allocation: LiveAllocationView | undefined;
  /** `null`: no profile saved yet. */
  profile: AccountProfileView | null | undefined;
  rules: LiveRulesView | undefined;
  follows: readonly SubscriptionView[] | undefined;
  /** When a preview last ran on this browser, or null. */
  previewedAt: string | null;
}

export const STATE_WORDS: Record<StepState, string> = {
  done: msg('Done'),
  todo: msg('Not yet'),
  admin: msg('Waiting for your admin'),
  blocked: msg('Needs an earlier step'),
  locked: msg('Needs a broker'),
  checking: msg('Checking'),
};

const checking = (key: GoingLiveStep['key'], title: string): GoingLiveStep => ({
  key,
  title,
  state: 'checking',
  detail: t('Checking…'),
  link: null,
});

export { atBroker };

/**
 * The steps that wait for a broker, each with what it asks (F34): listed in
 * full before a broker is linked, so the whole effort shows up front.
 */
const LOCKED_STEPS: readonly Pick<GoingLiveStep, 'key' | 'title' | 'detail'>[] = [
  {
    key: 'stage',
    title: msg('Portfolio stage'),
    detail: msg(
      'Move up one stage at a time, from Broker paper to Real money, once its checks pass.',
    ),
  },
  {
    key: 'allocation',
    title: msg('Allocation'),
    detail: msg('Set the most Stonks may hold in the account. Only you change it.'),
  },
  {
    key: 'profile',
    title: msg('Account profile'),
    detail: msg('Say where the broker holds the account and whether it is cash or margin.'),
  },
  {
    key: 'safeguards',
    title: msg('Safeguards'),
    detail: msg('Your admin turns on the checks every real-money order must pass.'),
  },
  {
    key: 'preview',
    title: msg('Preview the next orders'),
    detail: msg("A dry run through the broker's own check. It never sends an order."),
  },
];

/**
 * The whole path to real money for one portfolio, in order (F52): the
 * broker connection, the server's link to Interactive Brokers (only for an
 * IBKR account), the portfolio's stage, the allocation, the account
 * profile, the safeguards, a dry-run preview, and a follow switched to
 * Approve each trade or Automatic. Each step says whether it is done, who
 * acts, and where. Before a broker is linked, the steps that need one are
 * listed locked, each with what it asks (F34). Their links lead to the
 * sections of the same Going live page (F3).
 */
export function goingLiveSteps(f: GoingLiveFacts): GoingLiveStep[] {
  const p = f.portfolio;
  const settings = (fragment: string, label: string): StepLink => ({
    label: t(label),
    path: '/going-live',
    query: { portfolio: p.id },
    fragment,
  });

  if (!atBroker(p)) {
    return [
      brokerStep(f),
      ...LOCKED_STEPS.map((s) => ({
        ...s,
        title: t(s.title),
        detail: t(s.detail),
        state: 'locked' as const,
        link: null,
      })),
      modeStep(f),
    ];
  }

  const gateway = gatewayStep(f);
  return [
    brokerStep(f),
    ...(gateway ? [gateway] : []),
    stageStep(f, settings('stage', msg('Open the stage'))),
    f.allocation === undefined
      ? checking('allocation', t('Allocation'))
      : f.allocation.amount == null
        ? {
            key: 'allocation',
            title: t('Allocation'),
            state: 'todo',
            detail: t('Set the most Stonks may hold in this account. Nothing opens until you do.'),
            link: settings('allocation', msg('Set the allocation')),
          }
        : {
            key: 'allocation',
            title: t('Allocation'),
            state: 'done',
            detail: t('Set to {amount}. Only you change it.', {
              amount: formatMoney(f.allocation.amount, {
                currency: f.allocation.currency ?? p.base_currency,
              }),
            }),
            link: settings('allocation', msg('Change it')),
          },
    f.profile === undefined
      ? checking('profile', t('Account profile'))
      : f.profile === null
        ? {
            key: 'profile',
            title: t('Account profile'),
            state: 'todo',
            detail: t('Say where the broker holds the account and whether it is cash or margin.'),
            link: settings('account-profile', msg('Save the profile')),
          }
        : {
            key: 'profile',
            title: t('Account profile'),
            state: 'done',
            detail: t('Saved. It picks the account rules for this account.'),
            link: settings('account-profile', msg('Review it')),
          },
    safeguardsStep(f, settings),
    f.previewedAt
      ? {
          key: 'preview',
          title: t('Preview the next orders'),
          state: 'done',
          detail: t('Previewed on {date} on this device. Nothing was sent.', {
            date: formatDate(f.previewedAt),
          }),
          link: settings('preview', msg('Preview again')),
        }
      : {
          key: 'preview',
          title: t('Preview the next orders'),
          state: 'todo',
          detail: t("Run a dry run through the broker's own check. It never sends an order."),
          link: settings('preview', msg('Preview now')),
        },
    modeStep(f),
  ];
}

/**
 * The server's link to Interactive Brokers, or null for a broker reached
 * over its own web API (eToro, say), which needs none.
 */
function gatewayStep(f: GoingLiveFacts): GoingLiveStep | null {
  const title = t('Server linked to Interactive Brokers');
  if (f.portfolio.broker_connection_id) {
    if (f.connections === undefined || f.providers === undefined) {
      return checking('gateway', title);
    }
    const conn = f.connections.find((c) => c.id === f.portfolio.broker_connection_id);
    const provider = conn ? f.providers.find((x) => x.name === conn.provider) : undefined;
    if (!provider?.needs_gateway) return null;
  }
  if (f.gateways === undefined) return checking('gateway', title);
  const health = f.isAdmin ? { label: t('Open Health'), path: '/health' } : null;
  if (!f.gateways.configured || f.gateways.gateways.length === 0) {
    return {
      key: 'gateway',
      title,
      state: 'admin',
      detail: f.isAdmin
        ? t('Connect the server to Interactive Brokers and list this portfolio for it.')
        : t('Your admin connects the server to Interactive Brokers.'),
      link: health,
    };
  }
  const mine = f.gateways.gateways.find((g) => g.your_portfolios.includes(f.portfolio.name));
  if (!mine) {
    return {
      key: 'gateway',
      title,
      state: 'admin',
      detail: t(
        'The server talks to Interactive Brokers, but not for this portfolio yet. Your admin adds it.',
      ),
      link: health,
    };
  }
  const live = mine.mode === 'live';
  if (!mine.connected) {
    return {
      key: 'gateway',
      title,
      state: 'admin',
      detail: live
        ? t("The server's real-money link to Interactive Brokers is down right now.")
        : t("The server's paper link to Interactive Brokers is down right now."),
      link: health,
    };
  }
  return {
    key: 'gateway',
    title,
    state: 'done',
    detail: live
      ? t("The server's real-money link to Interactive Brokers is up.")
      : t("The server's paper link to Interactive Brokers is up."),
    link: health,
  };
}

function brokerStep(f: GoingLiveFacts): GoingLiveStep {
  const title = t('Broker connected');
  const p = f.portfolio;
  const connect: StepLink = { label: t('Connect a broker'), path: '/connections' };
  if (!atBroker(p)) {
    return {
      key: 'broker',
      title,
      state: 'todo',
      detail: t(
        'Connect a broker that can trade, such as Interactive Brokers or eToro, and link its account to a portfolio.',
      ),
      link: connect,
    };
  }
  if (!p.broker_connection_id) {
    // The server's own broker book (no connection row): the server's link is the broker.
    return {
      key: 'broker',
      title,
      state: 'done',
      detail: t('This portfolio trades through the broker the server is set up for.'),
      link: null,
    };
  }
  if (f.connections === undefined || f.providers === undefined) return checking('broker', title);
  const link: StepLink = {
    label: t('Open the connection'),
    path: `/connections/${p.broker_connection_id}`,
  };
  const conn = f.connections.find((c) => c.id === p.broker_connection_id);
  const provider = conn ? f.providers.find((x) => x.name === conn.provider) : undefined;
  if (!conn || conn.status !== 'active') {
    return {
      key: 'broker',
      title,
      state: 'todo',
      detail: t('The connection needs attention before Stonks can use it.'),
      link: conn ? link : connect,
    };
  }
  if (!provider?.can_trade) {
    return {
      key: 'broker',
      title,
      state: 'todo',
      detail: t('{broker} only reads. Link an account at a broker that can trade.', {
        broker: provider?.display_name ?? t('This broker'),
      }),
      link: connect,
    };
  }
  return {
    key: 'broker',
    title,
    state: 'done',
    detail: t('Linked to {broker}, which can take orders when you allow it.', {
      broker: provider.display_name,
    }),
    link,
  };
}

function stageStep(f: GoingLiveFacts, link: StepLink): GoingLiveStep {
  const title = t('Portfolio stage');
  if (f.stage === undefined) return checking('stage', title);
  const now = t(stageWords(f.stage.stage).label);
  if (f.stage.real_money) {
    return {
      key: 'stage',
      title,
      state: 'done',
      detail: t('At {stage}: real money moves, within your allocation.', { stage: now }),
      link,
    };
  }
  const next = f.report?.target ? t(stageWords(f.report.target).label) : null;
  const missing = (f.report?.checks ?? [])
    .filter((c) => c.passed === false)
    .map((c) => t(checkLabel(c.name)));
  const still = missing.length
    ? ` ${t('Still needed: {checks}.', { checks: missing.join(', ') })}`
    : '';
  return {
    key: 'stage',
    title,
    state: 'todo',
    detail: next
      ? `${t('At {stage}. Next is {next}, one stage at a time.', { stage: now, next })}${still}`
      : `${t('At {stage}.', { stage: now })}${still}`,
    link,
  };
}

function safeguardsStep(
  f: GoingLiveFacts,
  settings: (fragment: string, label: string) => StepLink,
): GoingLiveStep {
  const title = t('Safeguards');
  if (f.rules === undefined) return checking('safeguards', title);
  const all = f.rules.safeguards;
  const on = all.filter((r) => r.on).length;
  const link = settings('safeguards', msg('See the safeguards'));
  if (all.length > 0 && on === all.length) {
    return {
      key: 'safeguards',
      title,
      state: 'done',
      detail: t('All {n} are on.', { n: on }),
      link,
    };
  }
  return {
    key: 'safeguards',
    title,
    state: 'admin',
    detail: t(
      '{on} of {all} are on. Your admin turns them on; your own limits can only make them stricter.',
      { on, all: all.length },
    ),
    link,
  };
}

function modeStep(f: GoingLiveFacts): GoingLiveStep {
  const title = t('Switch a follow to Approve each trade or Automatic');
  if (f.follows === undefined) return checking('mode', title);
  const here = f.follows.filter((s) => s.portfolio_id === f.portfolio.id && s.enabled);
  const trading = here.filter((s) => s.mode === 'approve' || s.mode === 'auto');
  const today: StepLink = { label: t('Open Today'), path: '/' };
  if (trading.length) {
    const n = trading.length;
    return {
      key: 'mode',
      title,
      state: 'done',
      detail:
        n === 1
          ? t(
              "1 follow here uses Approve each trade or Automatic. Orders go out at this portfolio's stage.",
            )
          : t(
              "{n} follows here use Approve each trade or Automatic. Orders go out at this portfolio's stage.",
              { n },
            ),
      link: today,
    };
  }
  if (!here.length) {
    return {
      key: 'mode',
      title,
      state: 'todo',
      detail: t('Follow an approved strategy in this portfolio first, on Paper.'),
      link: { label: t('Browse strategies'), path: '/strategies' },
    };
  }
  return {
    key: 'mode',
    title,
    state: 'todo',
    detail: t(
      'Your follows here are Alerts only or Paper. Switch a follow on Today or on the strategy page. Automatic opens after enough paper days.',
    ),
    link: today,
  };
}
