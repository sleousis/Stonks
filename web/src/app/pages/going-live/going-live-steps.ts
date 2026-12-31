import type {
  AccountProfileView,
  ConnectionView,
  GateReportView,
  GatewayHealthView,
  LiveAllocationView,
  LiveRulesView,
  PathItemView,
  ProviderView,
  RealMoneyPathView,
  SubscriptionView,
} from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { formatDate, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { atBroker, checkLabel } from '../../shared/live-stages';
import { pathDetail, pathLink, pathTitle } from './path-words';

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
  /** The server's gate key (`paper_days`, `broker`, ...), or one of the console's own. */
  key: string;
  title: string;
  state: StepState;
  /** One plain sentence: what is true now, or what to do. */
  detail: string;
  link: StepLink | null;
  /** The earliest day the step can be done, for a step that counts sessions. */
  due?: string | null;
}

/** What the checklist knows about one portfolio. `undefined`: still loading. */
export interface GoingLiveFacts {
  portfolio: PortfolioRef;
  /** Every gate between paper and real money, checked by the server now. */
  path: RealMoneyPathView | undefined;
  isAdmin: boolean;
  gateways: GatewayHealthView | undefined;
  connections: readonly ConnectionView[] | undefined;
  providers: readonly ProviderView[] | undefined;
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

const checking = (key: string, title: string): GoingLiveStep => ({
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

/** The gate into real money: the console's own steps come just before it. */
const REAL_MONEY = 'stage_live_small';

/**
 * The whole way to real money for one portfolio, in one ordered list with
 * one count (F52, U-15): the server's gates (paper days to the Real money
 * stage) and, just before the last gate, what only the console knows (the
 * account profile, the safeguards, a preview), then a follow switched to
 * Approve each trade or Automatic. Each step says whether it is done, who
 * acts, and where. Before a broker is linked, the steps that need one are
 * listed locked, each with what it asks (F34). Their links lead to the
 * sections of the same Going live page (F3).
 */
export function goingLiveSteps(f: GoingLiveFacts): GoingLiveStep[] {
  if (f.path === undefined) return [];
  const linked = atBroker(f.portfolio);
  const steps = f.path.items.map((item) => gateStep(f, item, linked));
  const at = steps.findIndex((s) => s.key === REAL_MONEY);
  steps.splice(at < 0 ? steps.length : at, 0, ...ownSteps(f, linked));
  return [...steps, modeStep(f)];
}

/** Where a step is done on this page. */
function here(f: GoingLiveFacts, fragment: string, label: string): StepLink {
  return {
    label: t(label),
    path: '/going-live',
    query: { portfolio: f.portfolio.id },
    fragment,
  };
}

/** The server's gates that need a broker before anyone can act on them. */
const NEEDS_BROKER = new Set([
  'stage_gateway_readonly',
  'stage_broker_paper',
  'broker_paper_sessions',
  'kill_switch_drill',
  'rehearsals',
  'allocation',
  REAL_MONEY,
]);

const GATE_STATES: Record<PathItemView['state'], StepState> = {
  done: 'done',
  todo: 'todo',
  waiting: 'admin',
  later: 'blocked',
};

/** One of the server's gates, in console words. */
function gateStep(f: GoingLiveFacts, item: PathItemView, linked: boolean): GoingLiveStep {
  if (item.key === 'broker') return brokerAndLink(f);
  if (item.key === 'allocation' && linked) return allocationStep(f);
  const state = GATE_STATES[item.state];
  const locked = !linked && state !== 'done' && NEEDS_BROKER.has(item.key);
  return {
    key: item.key,
    title: pathTitle(item),
    state: locked ? 'locked' : state,
    detail: (state === 'todo' ? stillNeeded(f, item) : null) ?? pathDetail(item, locked),
    link: locked ? null : gateLink(f, item),
    due: item.due ?? null,
  };
}

function gateLink(f: GoingLiveFacts, item: PathItemView): StepLink | null {
  const link = pathLink(item.place, f.portfolio.id);
  return item.state === 'done' ? null : link;
}

/** What the next stage still needs, in the names the stage card uses. */
function stillNeeded(f: GoingLiveFacts, item: PathItemView): string | null {
  if (!f.report?.target || item.key !== `stage_${f.report.target}`) return null;
  const missing = f.report.checks
    .filter((c) => c.passed === false)
    .map((c) => t(checkLabel(c.name)));
  return missing.length
    ? t('Still needed: {checks}.', { checks: missing.join(', ') })
    : t('Every check passes. Move up when you are ready.');
}

/** The broker connection and the server's link to it: one step, done when both are. */
function brokerAndLink(f: GoingLiveFacts): GoingLiveStep {
  const broker = brokerStep(f);
  if (broker.state !== 'done') return broker;
  const gateway = gatewayStep(f);
  if (!gateway) return broker;
  if (gateway.state !== 'done') return { ...gateway, key: broker.key, title: broker.title };
  return { ...broker, detail: `${broker.detail} ${gateway.detail}` };
}

function allocationStep(f: GoingLiveFacts): GoingLiveStep {
  const title = t('Allocation');
  if (f.allocation === undefined) return checking('allocation', title);
  if (f.allocation.amount == null) {
    return {
      key: 'allocation',
      title,
      state: 'todo',
      detail: t('Set the most Stonks may hold in this account. Nothing opens until you do.'),
      link: here(f, 'allocation', msg('Set the allocation')),
    };
  }
  return {
    key: 'allocation',
    title,
    state: 'done',
    detail: t('Set to {amount}. Only you change it.', {
      amount: formatMoney(f.allocation.amount, {
        currency: f.allocation.currency ?? f.portfolio.base_currency,
      }),
    }),
    link: here(f, 'allocation', msg('Change it')),
  };
}

/** What the server's path does not list: the profile, the safeguards and a preview. */
function ownSteps(f: GoingLiveFacts, linked: boolean): GoingLiveStep[] {
  if (!linked) {
    return LOCKED_STEPS.map((s) => ({
      ...s,
      title: t(s.title),
      detail: t(s.detail),
      state: 'locked' as const,
      link: null,
    }));
  }
  return [profileStep(f), safeguardsStep(f), previewStep(f)];
}

function profileStep(f: GoingLiveFacts): GoingLiveStep {
  const title = t('Account profile');
  if (f.profile === undefined) return checking('profile', title);
  return f.profile === null
    ? {
        key: 'profile',
        title,
        state: 'todo',
        detail: t('Say where the broker holds the account and whether it is cash or margin.'),
        link: here(f, 'account-profile', msg('Save the profile')),
      }
    : {
        key: 'profile',
        title,
        state: 'done',
        detail: t('Saved. It picks the account rules for this account.'),
        link: here(f, 'account-profile', msg('Review it')),
      };
}

function previewStep(f: GoingLiveFacts): GoingLiveStep {
  const title = t('Preview the next orders');
  return f.previewedAt
    ? {
        key: 'preview',
        title,
        state: 'done',
        detail: t('Previewed on {date} on this device. Nothing was sent.', {
          date: formatDate(f.previewedAt),
        }),
        link: here(f, 'preview', msg('Preview again')),
      }
    : {
        key: 'preview',
        title,
        state: 'todo',
        detail: t("Run a dry run through the broker's own check. It never sends an order."),
        link: here(f, 'preview', msg('Preview now')),
      };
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
  if (!f.gateways.configured) {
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
  const mine = f.gateways.portfolios?.find((g) => g.portfolio_id === f.portfolio.id);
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
  if (mine.status !== 'connected') {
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

function safeguardsStep(f: GoingLiveFacts): GoingLiveStep {
  const title = t('Safeguards');
  if (f.rules === undefined) return checking('safeguards', title);
  const all = f.rules.safeguards;
  const on = all.filter((r) => r.on).length;
  const link = here(f, 'safeguards', msg('See the safeguards'));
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
