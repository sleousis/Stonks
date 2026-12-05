import type { OnboardingStepView, OnboardingView, SystemCheckView } from '../../api/models';
import type { OnboardingStepId } from '../../api/onboarding.service';

/** What each first-run step asks, in trader words. */
export const STEP_COPY: Record<OnboardingStepId, { title: string; lead: string; done: string }> = {
  account: {
    title: 'Protect your account',
    lead: 'Your password and a code from your authenticator app keep your money safe.',
    done: 'Your authenticator app is set up.',
  },
  portfolio: {
    title: 'Open a paper portfolio',
    lead: 'A portfolio holds the trades a strategy makes for you. Following on Paper opens one for you.',
    done: 'You have a portfolio.',
  },
  data: {
    title: 'Choose what to watch',
    lead: 'Save the tickers you care about as a list. Today and the charts can show only them.',
    done: 'You have a list.',
  },
  follow: {
    title: 'Follow a strategy',
    lead: 'Get its signals, or let it trade your paper portfolio.',
    done: 'You follow a strategy.',
  },
  alerts: {
    title: 'Turn on alerts',
    lead: 'Pick one. Signals reach this device or your Telegram chat, even when the console is closed.',
    done: 'This account gets alerts on a device or in Telegram.',
  },
};

/** The admin's install checks: what each means and where to fix it. */
export const SYSTEM_COPY: Record<
  SystemCheckView['id'],
  { title: string; fix: string; link: string }
> = {
  data_source: {
    title: 'Data source key',
    fix: 'Add the market data key on the server, then check the sources here.',
    link: '/data',
  },
  first_ingest: { title: 'First data load', fix: 'Load prices for a few tickers.', link: '/data' },
  strategies: {
    title: 'Strategies to follow',
    fix: 'Install the starter set: three simple strategies go on trial.',
    link: '/strategies',
  },
  backup: { title: 'Backups', fix: 'Make the first backup.', link: '/ops/schedule' },
  scheduler: {
    title: 'Scheduler',
    fix: 'Start the scheduler so the daily runs happen on their own.',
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
  return orderedSteps(view.steps).find((s) => s.state === 'todo')?.id ?? null;
}

/** "2 of 3 done": the steps that matter, so the optional ones never hold it back (FR-01). */
export function progressText(steps: readonly OnboardingStepView[]): string {
  const counted = steps.filter((s) => !s.optional);
  const done = counted.filter((s) => s.state === 'done').length;
  const skipped = counted.filter((s) => s.state === 'skipped').length;
  const base = `${done} of ${counted.length} done`;
  // Optional steps done count apart, so three ticks never read as "2 of 3" (F107).
  const extra = steps.filter((s) => s.optional && s.state === 'done').length;
  const withExtra = extra ? `${base}, plus ${extra} optional` : base;
  return skipped ? `${withExtra}, ${skipped} skipped` : withExtra;
}

/** Split typed tickers on commas, spaces or new lines, upper-cased, once each. */
export function parseTickerText(text: string): string[] {
  const seen = new Set<string>();
  for (const raw of text.split(/[\s,;]+/)) {
    const t = raw.trim().toUpperCase();
    if (t) seen.add(t);
  }
  return [...seen];
}
