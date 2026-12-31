import type { DraftJob, DraftJobs, FlowResultView } from '../../api/models';
import { flowSummary } from '../../../testing/flow-fixtures';
import { type TestResult, newestTest, testStand } from './last-test';

function run(result: unknown, over: Partial<DraftJob> = {}, finished = '2026-12-30T10:00:00Z') {
  return {
    job: {
      id: 'j',
      kind: 'backtest',
      status: 'succeeded',
      progress: 1,
      params: {},
      created_at: finished,
      finished_at: finished,
      result,
    },
    request: {},
    ...over,
  } as DraftJob;
}

function summary(verdict: string, next: string): FlowResultView {
  const base = flowSummary();
  return {
    ...base,
    verdict: { ...base.verdict, code: verdict },
    next: { ...base.next, code: next },
  } as FlowResultView;
}

const jobs = (over: Partial<DraftJobs>): DraftJobs => ({ backtest: null, lab_run: null, ...over });

/** The newest test's own result, read apart from the list. */
const standOf = (all: DraftJobs) =>
  testStand(all, (newestTest(all)?.job.result as TestResult | null) ?? null);

describe('testStand (U-18)', () => {
  it('asks for a test before the trial when there is none', () => {
    const s = standOf(jobs({}));
    expect(s.ready).toBe(false);
    expect(s.verdict).toBe('It has not been tested yet.');
    expect(s.first?.tab).toBe('test');
  });

  it('carries "Too few trades to judge" with what to do first', () => {
    const quick = run({ summary: summary('too_few', 'longer') }, { quick: {} as never });
    const s = standOf(jobs({ backtest: quick }));
    expect(s).toMatchObject({ ready: false, source: 'quick', finishedAt: '2026-12-30T10:00:00Z' });
    expect(s.verdict).toMatch(/too few/i);
    expect(s.first).toMatchObject({ tab: 'test' });
    expect(s.first!.step.length).toBeGreaterThan(5);
  });

  it('sends a rule change to the Build tab', () => {
    const s = standOf(
      jobs({ backtest: run({ summary: summary('worse_than_market', 'change_one') }) }),
    );
    expect(s.first?.tab).toBe('build');
  });

  it('is ready when the result beats luck', () => {
    const s = standOf(jobs({ backtest: run({ summary: summary('beats_luck', 'trial') }) }));
    expect(s).toMatchObject({ ready: true, first: null });
  });

  it('does not lean on a test of older rules', () => {
    const old = run({ summary: summary('beats_luck', 'trial') }, { rules_changed: true });
    const s = standOf(jobs({ backtest: old }));
    expect(s.ready).toBe(false);
    expect(s.verdict).toContain('before your last change');
  });

  it('reads the newest of the two, and a lab run that did not hold up', () => {
    const good = run({ summary: summary('beats_luck', 'trial') }, {}, '2026-12-01T10:00:00Z');
    const lab = run({ robustness: 'did_not_survive' }, {}, '2026-12-02T10:00:00Z');
    const s = standOf(jobs({ backtest: good, lab_run: lab }));
    expect(s).toMatchObject({ ready: false, source: 'lab' });
    expect(s.first?.tab).toBe('build');
  });

  it('skips a test that failed or still runs', () => {
    const failed = run(null);
    failed.job.status = 'failed';
    expect(standOf(jobs({ backtest: failed })).source).toBeNull();
  });
});
