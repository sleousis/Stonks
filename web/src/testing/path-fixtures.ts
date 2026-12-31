import type { PathItemView, RealMoneyPathView } from '../app/api/models';

function item(
  key: string,
  state: PathItemView['state'],
  detail: string,
  over: Partial<PathItemView> = {},
): PathItemView {
  return { key, title: key, state, detail, action: null, place: null, ...over };
}

/** The server's twelve gates of a book in broker paper, in their order. */
export const PATH_ITEMS: readonly PathItemView[] = [
  item('paper_days', 'done', 'Paper days: 20 of 20.', { value: 20, required: 20 }),
  item('recent_replay', 'done', 'x', { value: 5 }),
  item('go_live', 'done', 'Every followed strategy is approved.'),
  item('broker', 'done', 'The portfolio trades at a broker.'),
  item('account_checks', 'done', 'Your account may use real money.'),
  item('stage_gateway_readonly', 'done', 'This gate is passed.'),
  item('stage_broker_paper', 'done', 'This gate is passed.'),
  item('broker_paper_sessions', 'todo', 'Broker paper sessions: 3 of 20.', {
    value: 3,
    required: 20,
    action: "Let the book trade at the broker's paper account each session.",
    place: 'stage',
  }),
  item('kill_switch_drill', 'waiting', 'No passing Stop trading drill yet.', {
    action: 'Your admin runs the Stop trading drill (stonks halts drill).',
    place: 'admin',
  }),
  item('rehearsals', 'waiting', 'Still to rehearse: the time-off drill.', {
    action: 'Your admin rehearses each one, then records it (stonks live rehearsal record).',
    place: 'admin',
  }),
  item('allocation', 'todo', 'No allocation is set.', { place: 'allocation' }),
  item('stage_live_small', 'todo', 'Still needed: allocation set.', {
    action: 'Open the stage to see what each check needs.',
    place: 'stage',
  }),
];

export const PATH_KEYS = PATH_ITEMS.map((i) => i.key);

/** The path of one portfolio, with some gates changed by key. */
export function pathView(
  over: Partial<RealMoneyPathView> = {},
  changed: Record<string, Partial<PathItemView>> = {},
): RealMoneyPathView {
  const items = PATH_ITEMS.map((i) => ({ ...i, ...changed[i.key] }));
  return {
    portfolio_id: 'pf_b',
    stage: 'broker_paper',
    next_key: items.find((i) => i.state !== 'done')?.key ?? null,
    ready: items.every((i) => i.state === 'done'),
    items,
    ...over,
  };
}

/** Every gate passed. */
export function walkedPath(): RealMoneyPathView {
  return pathView(
    { stage: 'live_small' },
    Object.fromEntries(PATH_KEYS.map((k) => [k, { state: 'done' as const, action: null }])),
  );
}
