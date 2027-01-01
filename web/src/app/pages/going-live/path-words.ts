import type { PathItemView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { checkLabel } from '../../shared/live-stages';
import type { StepLink } from './going-live-steps';

/** Each gate's name in console words, by its key (the server's title otherwise). */
const PATH_TITLES: Record<string, string> = {
  paper_days: msg('Paper days'),
  recent_replay: msg('Recent sessions replay cleanly'),
  go_live: msg('Followed strategies approved'),
  broker: msg('Broker connected'),
  account_checks: msg('Your account checks'),
  stage_gateway_readonly: msg('Broker read-only stage'),
  stage_broker_paper: msg('Broker paper stage'),
  broker_paper_sessions: msg('Broker paper sessions'),
  kill_switch_drill: msg('Stop trading tested'),
  rehearsals: msg('Rehearsals'),
  allocation: msg('Allocation'),
  stage_live_small: msg('Real money stage (small)'),
};

/** The same two steps at an exchange with no paper account, by the server's title. */
const PRACTICE_TITLES: Record<string, string> = {
  'Practice stage': msg('Practice stage'),
  'Practice sessions': msg('Practice sessions'),
};

export function pathTitle(item: Pick<PathItemView, 'key' | 'title'>): string {
  const known = PRACTICE_TITLES[item.title] ?? PATH_TITLES[item.key];
  return known ? t(known) : item.title;
}

/**
 * The server's fixed sentences on a gate (`production/live/path.py`), listed
 * here so the translation carries them. One with a name or a number in it
 * is put together below, or shown as the server wrote it.
 */
export const PATH_SENTENCES: readonly string[] = [
  msg('No follow in this portfolio yet.'),
  msg('Resume the plan. Stonks counts each session it holds its mix on paper.'),
  msg('Keep the plan on paper. Stonks counts each session it holds its mix.'),
  msg('Let the plan ask you first or act by itself, on paper.'),
  msg('A fixed mix has no strategy to replay.'),
  msg('A fixed mix needs no lab test.'),
  msg('Follow an approved strategy here on Paper.'),
  msg('Keep the follow on Paper. Stonks counts each session.'),
  msg('There is nothing to replay before a strategy trades here.'),
  msg('There are no prices to replay yet.'),
  msg('Your admin downloads the prices.'),
  msg('The replay is switched off.'),
  msg('Fix what the replay names, then check again.'),
  msg('No followed strategy to check yet.'),
  msg('Follow an approved strategy.'),
  msg('Run the approval check and approve the strategy, or stop following it.'),
  msg('Every followed strategy is approved.'),
  msg('Your account may use real money.'),
  msg('This gate is passed.'),
  msg('Every gate is behind you.'),
  msg('Starts once the portfolio is in broker paper.'),
  msg("Let the book trade at the broker's paper account each session."),
  msg('Starts once the portfolio is in practice.'),
  msg('Let the book practise each session. Nothing is sent to the exchange.'),
  msg('Every rehearsal passed at the broker.'),
  msg('No passing Stop trading drill yet.'),
  msg('Passed at the gate into real money.'),
  msg('No amount is set, so nothing opens.'),
  msg('Set the most Stonks may hold in this account.'),
  msg('The amount to trade is set.'),
  msg('The portfolio trades at a broker.'),
  msg('No broker is linked to this portfolio.'),
  msg('Connect a broker that can trade and link its account here.'),
  msg('Follow an approved strategy here on Paper.'),
  msg('No replay ran with this report.'),
  msg('Open the stage to check again.'),
  msg('Every check passes. Move up when you are ready.'),
  msg('Move up one stage on the stage card.'),
  msg('Open the stage to see what each check needs.'),
];

const STILL_NEEDED = 'Still needed: ';
/** A fixed mix plan counts from its first day, also at 0. */
// check-i18n: not shown, it only recognises the server's sentence.
const PLAN_DAYS = 'Paper days of your plan: ';

/** The one action that clears a gate, except for the admin's own commands. */
function pathAction(item: PathItemView): string {
  if (!item.action || item.state === 'done') return '';
  if (item.place !== 'admin') return t(item.action);
  if (item.key === 'kill_switch_drill') return t('Your admin runs this test.');
  if (item.key === 'rehearsals') return t('Your admin rehearses each one and records it.');
  return t(item.action);
}

/**
 * Where a gate stands and what clears it, in one or two sentences. A `locked`
 * gate has no link yet, so it says only where it stands.
 */
export function pathDetail(item: PathItemView, locked = false): string {
  const count = { n: Number(item.value ?? 0), need: Number(item.required ?? 0) };
  const counted = item.required != null && item.value != null;
  let where = t(item.detail);
  if (item.key === 'paper_days' && counted && (count.n > 0 || item.detail.startsWith(PLAN_DAYS))) {
    where = t('{n} of {need} paper days.', { ...count, n: Math.min(count.n, count.need) });
  } else if (item.key === 'broker_paper_sessions' && counted && item.state !== 'later') {
    const days = {
      ...count,
      n: item.state === 'done' ? Math.max(count.n, count.need) : count.n,
    };
    where =
      item.title in PRACTICE_TITLES
        ? t('{n} of {need} practice sessions.', days)
        : t("{n} of {need} sessions at the broker's paper account.", days);
  } else if (item.key === 'recent_replay' && item.state === 'done' && item.value) {
    where = t('The last {n} sessions replay without a problem.', count);
  } else if (item.key === 'rehearsals' && counted && item.state !== 'done') {
    where = t('{n} of {need} rehearsals passed.', count);
  } else if (item.key.startsWith('stage_') && item.detail.startsWith(STILL_NEEDED)) {
    // The server lists its checks by name: say them as the stage card does.
    const checks = item.detail.slice(STILL_NEEDED.length).replace(/\.$/, '').split(', ');
    where = t('Still needed: {checks}.', {
      checks: checks.map((c) => checkLabel(c.replaceAll(' ', '_'))).join(', '),
    });
  } else if (item.key.startsWith('stage_') && item.state === 'later') {
    where = t('Comes after the stage before it.');
  }
  return [where, locked ? '' : pathAction(item)].filter(Boolean).join(' ');
}

/**
 * Where an item's action is done, as a console link. `admin` has none:
 * an admin acts there, outside this person's console.
 */
export function pathLink(place: PathItemView['place'], portfolioId: string): StepLink | null {
  const here = (fragment: string, label: string): StepLink => ({
    label: t(label),
    path: '/going-live',
    fragment,
    query: { portfolio: portfolioId },
  });
  switch (place) {
    case 'follows':
      return { label: t('Open Today'), path: '/' };
    case 'strategies':
      return { label: t('Browse strategies'), path: '/strategies' };
    case 'plans':
      return { label: t('Open your plans'), path: '/plans' };
    case 'connections':
      return { label: t('Connect a broker'), path: '/connections' };
    case 'profile':
      return { label: t('Open your profile'), path: '/profile' };
    case 'stage':
      return here('stage', msg('Open the stage'));
    case 'allocation':
      return here('allocation', msg('Set the allocation'));
    default:
      return null;
  }
}
