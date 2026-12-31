import { PATH_ITEMS } from '../../../testing/path-fixtures';
import { pathDetail, pathLink, pathTitle } from './path-words';

describe('path words', () => {
  const gate = (key: string) => PATH_ITEMS.find((i) => i.key === key)!;

  it('maps each place to a console route, and an admin step to none', () => {
    expect(pathLink('follows', 'pf_b')).toEqual({ label: 'Open Today', path: '/' });
    expect(pathLink('stage', 'pf_b')).toEqual({
      label: 'Open the stage',
      path: '/going-live',
      fragment: 'stage',
      query: { portfolio: 'pf_b' },
    });
    expect(pathLink('admin', 'pf_b')).toBeNull();
    expect(pathLink(null, 'pf_b')).toBeNull();
  });

  it('names a gate in console words, and an unknown one by the server title', () => {
    expect(pathTitle({ key: 'kill_switch_drill', title: 'Stop trading drill' })).toBe(
      'Stop trading tested',
    );
    expect(pathTitle({ key: 'new_gate', title: 'A new gate' })).toBe('A new gate');
  });

  it('says where a gate stands, then what clears it', () => {
    expect(pathDetail(gate('paper_days'))).toBe('20 of 20 paper days.');
    expect(pathDetail(gate('recent_replay'))).toBe('The last 5 sessions replay without a problem.');
    expect(pathDetail(gate('broker_paper_sessions'))).toBe(
      "3 of 20 sessions at the broker's paper account. Let the book trade at the broker's paper account each session.",
    );
    expect(pathDetail(gate('kill_switch_drill'))).toBe(
      'No passing Stop trading drill yet. Your admin runs this test.',
    );
  });

  it('names what a stage still needs as the stage card does', () => {
    const item = {
      ...gate('stage_live_small'),
      detail: 'Still needed: paper days, account profile set.',
    };
    expect(pathDetail(item)).toMatch(/^Still needed: Paper days done, Account profile saved\./);
    // Locked until a broker is linked: no action to take, so none is named.
    expect(pathDetail(item, true)).toBe('Still needed: Paper days done, Account profile saved.');
  });

  it('leads a fixed mix to its plans', () => {
    expect(pathLink('plans', 'pf_b')).toMatchObject({ path: '/plans' });
    expect(pathLink('admin', 'pf_b')).toBeNull();
  });

  it('names Practice at an exchange with no paper account (REQ-LEAD-COIN-18)', () => {
    expect(pathTitle({ key: 'stage_broker_paper', title: 'Practice stage' })).toBe(
      'Practice stage',
    );
    expect(pathTitle({ key: 'stage_broker_paper', title: 'Broker paper stage' })).toBe(
      'Broker paper stage',
    );
    const sessions = {
      key: 'broker_paper_sessions',
      title: 'Practice sessions',
      state: 'todo',
      detail: 'Practice sessions: 3 of 20.',
      action: 'Let the book practise each session. Nothing is sent to the exchange.',
      place: 'stage',
      value: 3,
      required: 20,
    } as Parameters<typeof pathDetail>[0];
    expect(pathDetail(sessions)).toBe(
      '3 of 20 practice sessions. Let the book practise each session. Nothing is sent to the exchange.',
    );
  });

  it('never claims a replay that did not run', () => {
    const off = { ...gate('recent_replay'), value: null, detail: 'The replay is switched off.' };
    expect(pathDetail(off)).toBe('The replay is switched off.');
  });
});
