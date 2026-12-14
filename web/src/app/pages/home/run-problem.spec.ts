import type { TickRun } from '../../api/models';
import { runProblem } from './run-problem';

const run = (status: TickRun['status'], summary: object | null): TickRun =>
  ({
    id: 't1',
    started_at: '2026-12-11T21:15:00Z',
    finished_at: '2026-12-11T21:16:00Z',
    status,
    summary,
  }) as TickRun;

describe('runProblem (REQ-UX-TODAY-11)', () => {
  it('has nothing to say about a run that is fine or under way', () => {
    expect(runProblem(run('ok', null))).toBeNull();
    expect(runProblem(run('running', null))).toBeNull();
  });

  it('gives the plain reason of a failed run, never the raw error', () => {
    const raw = { error: "KeyError: 'AAA'", error_type: 'KeyError' };
    expect(runProblem(run('error', raw))).toBe('Something went wrong inside Stonks.');
    expect(runProblem(run('error', { error: 'x', error_type: 'Interrupted' }))).toBe(
      'Stonks stopped while it was working.',
    );
    expect(runProblem(run('error', null))).toBe('Something went wrong inside Stonks.');
  });

  it("gives the reader's own portfolio's reason when the run was partly done", () => {
    const own = {
      portfolios: { pf_1: { status: 'error', error: 'late', error_type: 'TickTimeoutError' } },
    };
    expect(runProblem(run('partial', own))).toBe('It took too long and was stopped.');
    expect(runProblem(run('partial', { portfolios: { pf_1: { status: 'partial' } } }))).toBe(
      'At least one order could not be sent. Open the run to see which.',
    );
    expect(runProblem(run('partial', { orders_placed: 2, fills: 1 }))).toBe(
      'At least one order could not be sent. Open the run to see which.',
    );
  });

  it('says so when only other portfolios had trouble', () => {
    expect(runProblem(run('partial', { portfolios: { pf_1: { status: 'ok' } } }))).toBe(
      'Your portfolio was not affected.',
    );
    expect(runProblem(run('partial', { portfolios: {} }))).toBe('Your portfolio was not affected.');
    expect(runProblem(run('partial', {}))).toBe('Your portfolio was not affected.');
  });
});
