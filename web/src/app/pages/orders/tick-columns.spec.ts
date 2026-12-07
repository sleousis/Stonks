import type { TickRun } from '../../api/models';
import { TICK_COLUMNS, tickCount, tickMs, tickTitle } from './tick-columns';

function run(over: Partial<TickRun> = {}): TickRun {
  return {
    id: 'tick_2026-12-02_f1017f8b',
    as_of: '2026-12-02',
    status: 'ok',
    started_at: '2026-12-06T18:23:00Z',
    finished_at: '2026-12-06T18:23:00.200Z',
    summary: { orders_placed: 0, fills: 0 },
    ...over,
  };
}

describe('trading run columns', () => {
  it('counts orders and fills as 0 once the run has a summary, a dash before', () => {
    expect(tickCount(run(), 'orders_placed')).toBe(0);
    expect(tickCount(run({ summary: {} }), 'fills')).toBe(0);
    expect(tickCount(run({ summary: { fills: 3 } }), 'fills')).toBe(3);
    expect(tickCount(run({ status: 'running', summary: null }), 'fills')).toBeNull();
  });

  it('measures how long a run took, and nothing while it runs', () => {
    expect(tickMs(run())).toBe(200);
    expect(tickMs(run({ finished_at: null }))).toBeNull();
  });

  it('titles a run by its trading day, older rows by when they ran', () => {
    expect(tickTitle(run())).toBe('2026-12-02');
    expect(tickTitle(run({ as_of: null }))).toBe('2026-12-06T18:23:00Z');
  });

  it('shows the trading day, the result and the counts first', () => {
    const keys = TICK_COLUMNS.map((c) => c.key);
    expect(keys.slice(0, 3)).toEqual(['as_of', 'status', 'outcome']);
    const byKey = Object.fromEntries(TICK_COLUMNS.map((c) => [c.key, c]));
    expect(byKey['orders'].format).toBe('integer');
    expect(byKey['fills'].format).toBe('integer');
    expect(byKey['duration'].format).toBe('duration');
    expect(byKey['duration'].duration?.(run())).toBe(200);
    // the status filter above the table is the facet; sameness is hoisted
    expect(byKey['as_of'].hoist).toBe('never');
  });
});
