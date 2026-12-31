import type { OnboardingStepView, OnboardingView, SystemCheckView } from '../../api/models';
import type { OnboardingStepId } from '../../api/onboarding.service';
import { msg, t } from '../../core/i18n/translate';

/** What each first-run step asks, in trader words. */
export const STEP_COPY: Record<OnboardingStepId, { title: string; lead: string; done: string }> = {
  account: {
    title: msg('Protect your account'),
    lead: msg('Your password and a code from your authenticator app keep your money safe.'),
    done: msg('Your authenticator app is set up.'),
  },
  portfolio: {
    title: msg('Open a paper portfolio'),
    lead: msg(
      'A portfolio holds the trades a strategy makes for you. Following on Paper opens one for you.',
    ),
    done: msg('You have a portfolio.'),
  },
  data: {
    title: msg('Choose what to watch'),
    lead: msg(
      'Save the tickers you care about as a list. Today and the charts can show only them.',
    ),
    done: msg('You have a list.'),
  },
  follow: {
    title: msg('Follow a strategy'),
    lead: msg('Get its signals, or let it trade your paper portfolio.'),
    done: msg('You follow a strategy.'),
  },
  alerts: {
    title: msg('Turn on alerts'),
    lead: msg(
      'Pick one. Signals reach this device or your Telegram chat, even when the console is closed.',
    ),
    done: msg('This account gets alerts on a device or in Telegram.'),
  },
};

/**
 * The words of a step. With no way to send alerts on this server, the alerts
 * step says where they show and asks for nothing (REQ-NOTIF-PREF-16).
 */
export function stepCopy(
  id: OnboardingStepId,
  view: Pick<OnboardingView, 'alert_channels'>,
): { title: string; lead: string; done: string } {
  if (id !== 'alerts' || canTurnOnAlerts(view)) return STEP_COPY[id];
  return {
    title: msg('Where alerts show'),
    lead: msg('Alerts show in your Inbox. Push and Telegram are not set up on this server.'),
    done: STEP_COPY.alerts.done,
  };
}

/** Push or Telegram can be turned on here. True while the server has not said. */
export function canTurnOnAlerts(view: Pick<OnboardingView, 'alert_channels'>): boolean {
  return view.alert_channels ? view.alert_channels.length > 0 : true;
}

/** The admin's install checks: what each means and where to fix it. */
export const SYSTEM_COPY: Record<
  SystemCheckView['id'],
  { title: string; fix: string; link: string }
> = {
  data_source: {
    title: msg('Data source key'),
    fix: msg('Add the market data key on the server, then check the sources here.'),
    link: '/data',
  },
  first_ingest: {
    title: msg('First data load'),
    fix: msg('Load prices for a few tickers.'),
    link: '/data',
  },
  strategies: {
    title: msg('Strategies to follow'),
    fix: msg('Install the starter set: three simple strategies go on trial.'),
    link: '/strategies',
  },
  backup: { title: msg('Backups'), fix: msg('Make the first backup.'), link: '/ops/schedule' },
  scheduler: {
    title: msg('Scheduler'),
    fix: msg('Start the scheduler so the daily runs happen on their own.'),
    link: '/ops/schedule',
  },
};

/**
 * The order the guide shows its steps (FR-01): the no-broker path first
 * (follow a strategy, turn on alerts), then the optional ones.
 */
export const STEP_ORDER: readonly OnboardingStepId[] = [
  'account',
  'follow',
  'alerts',
  'portfolio',
  'data',
];

/** The steps in the guide's order. */
export function orderedSteps(steps: readonly OnboardingStepView[]): OnboardingStepView[] {
  const rank = (id: OnboardingStepId) => {
    const i = STEP_ORDER.indexOf(id);
    return i < 0 ? STEP_ORDER.length : i;
  };
  return [...steps].sort((a, b) => rank(a.id) - rank(b.id));
}

/** Every step that matters is done or skipped: the ones the server marks optional may wait. */
export function setupComplete(steps: readonly OnboardingStepView[]): boolean {
  return steps.every((s) => s.state !== 'todo' || s.optional);
}

/** Whether Today shows the guide: not closed and something that matters is left. */
export function showSetup(view: OnboardingView): boolean {
  return view.show && !view.dismissed && !setupComplete(view.steps);
}

/** The step to open first: the first still to do in the guide's order, else none. */
export function currentStep(view: OnboardingView): OnboardingStepId | null {
  return (
    orderedSteps(view.steps).find(
      (s) => s.state === 'todo' && (s.id !== 'alerts' || canTurnOnAlerts(view)),
    )?.id ?? null
  );
}

/** "2 of 3 done": the steps that matter, so the optional ones never hold it back (FR-01). */
export function progressText(steps: readonly OnboardingStepView[]): string {
  const counted = steps.filter((s) => !s.optional);
  const done = counted.filter((s) => s.state === 'done').length;
  const skipped = counted.filter((s) => s.state === 'skipped').length;
  const base = t('{done} of {total} done', { done, total: counted.length });
  // Optional steps done count apart, so three ticks never read as "2 of 3" (F107).
  const extra = steps.filter((s) => s.optional && s.state === 'done').length;
  const withExtra = extra ? t('{base}, plus {n} optional', { base, n: extra }) : base;
  return skipped ? t('{base}, {n} skipped', { base: withExtra, n: skipped }) : withExtra;
}

/** Split typed tickers on commas, spaces or new lines, upper-cased, once each. */
export function parseTickerText(text: string): string[] {
  const seen = new Set<string>();
  for (const raw of text.split(/[\s,;]+/)) {
    const code = raw.trim().toUpperCase();
    if (code) seen.add(code);
  }
  return [...seen];
}
