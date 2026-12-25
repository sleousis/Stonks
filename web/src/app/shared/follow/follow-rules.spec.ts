import { sub } from '../../../testing/home-fixtures';
import {
  blockerDetail,
  gateChecklist,
  gatedModesLocked,
  lockedModesLine,
  paperProgress,
  pausedNote,
} from './follow-rules';

describe('follow rules (FR-03, PO-02)', () => {
  it('opens the gated modes once the gate passes', () => {
    expect(gatedModesLocked(sub())).toBe(false);
    expect(lockedModesLine(sub())).toBeNull();
    expect(blockerDetail(sub())).toBeNull();
  });

  it('says both modes need a broker portfolio and the paper days', () => {
    const waiting = sub({
      mode: 'notify',
      portfolio_id: null,
      paper_days_completed: 0,
      auto_blockers: ['auto mode needs a portfolio', '0 of 20 paper trading days completed'],
    });
    expect(lockedModesLine(waiting)).toBe(
      'More modes unlock with a broker portfolio after 20 paper days.',
    );
    // Alerts only collects no paper days and the portfolio is in the line.
    expect(blockerDetail(waiting)).toBeNull();
  });

  it('a paper follow says how far it has come, never repeating the server line', () => {
    const paper = sub({
      paper_days_completed: 12,
      auto_blockers: [
        'auto mode needs a broker portfolio',
        '12 of 20 paper trading days completed without a risk breach',
      ],
    });
    expect(lockedModesLine(paper)).toBe(
      'More modes unlock with a broker portfolio after 20 paper days.',
    );
    expect(blockerDetail(paper)).toBe('Your paper days: 12 of 20.');
  });

  it('names only what is missing', () => {
    expect(lockedModesLine(sub({ paper_days_completed: 4 }))).toBe(
      'More modes unlock after 20 paper days.',
    );
    expect(lockedModesLine(sub({ auto_blockers: ['auto mode needs a broker portfolio'] }))).toBe(
      'More modes unlock with a broker portfolio.',
    );
  });

  it('shows other blockers as sentences in trader words (UX-09)', () => {
    const s = sub({ auto_blockers: ['the strategy is not active', 'the portfolio is paused'] });
    expect(lockedModesLine(s)).toBe('More modes are closed for now.');
    expect(blockerDetail(s)).toBe('The strategy is not approved yet. The portfolio is paused.');
  });

  it('counts paper days in the vocabulary words (M8)', () => {
    expect(paperProgress(sub({ paper_days_completed: 4 }))).toBe('Your paper days: 4 of 20.');
    expect(paperProgress(sub({ paper_days_completed: 20 }))).toBeNull();
  });
});

describe('gateChecklist (ACCT-UX-5)', () => {
  it('lists each check as passed once the gate is open', () => {
    const open = sub({ paper_days_completed: 20, paper_days_required: 20, auto_blockers: [] });
    expect(gateChecklist(open).map((l) => [l.label, l.value])).toEqual([
      ['Paper days', 'Passed, 20 of 20'],
      ['Broker portfolio', 'Passed'],
    ]);
  });

  it('marks each missing check failed, with the reason in words', () => {
    const shut = sub({
      paper_days_completed: 4,
      paper_days_required: 20,
      auto_blockers: [
        'auto mode needs a broker portfolio',
        '4 of 20 paper trading days',
        'risk breach in the last 5 days',
      ],
    });
    expect(gateChecklist(shut).map((l) => [l.label, l.value])).toEqual([
      ['Paper days', 'Failed, 4 of 20'],
      ['Broker portfolio', 'Failed, none linked'],
      ['Other check', 'Failed, Risk breach in the last 5 days.'],
    ]);
  });
});

describe('why a follow is paused (ACCT-PF-5, SUB-12, SUB-14)', () => {
  const note = (paused_reason: string | null, mode: 'auto' | 'approve' = 'auto') =>
    pausedNote(sub({ mode, paused_reason }));

  it('says nothing for a running follow', () => {
    expect(note(null)).toBeNull();
  });

  it('names the mode that stopped', () => {
    expect(note('portfolio_paused', 'approve')).toMatch(/^Approve each trade is paused\. /);
    expect(note('portfolio_paused')).toBe(
      'Automatic is paused. You paused its portfolio. Once the portfolio runs again, turn this follow off and on to start it.',
    );
  });

  it('keeps the reason you typed when you archived the portfolio', () => {
    expect(note('portfolio_archived: done: moved to IBKR')).toContain(
      'You put its portfolio in the archive: “done: moved to IBKR”.',
    );
  });

  it('says what happened to the strategy', () => {
    expect(note('strategy_not_active: shadow')).toBe(
      'Automatic is paused. The strategy went back on trial. It can start again once the strategy is approved.',
    );
    expect(note('strategy_not_active: retired')).toContain('The strategy was stopped.');
    expect(note('strategy_not_active: missing')).toContain('The strategy is not approved.');
  });

  it('says what happened at the broker and how to start again', () => {
    const again = 'To start it again, turn this follow off and on.';
    expect(note('connection_removed')).toBe(
      `Automatic is paused. Its broker connection was removed. ${again}`,
    );
    expect(note('broker_drift: report 12 found 2 unexplained items')).toContain(
      'The holdings at the broker do not match the ones in Stonks.',
    );
    expect(note('broker_error: TimeoutError: no answer')).toBe(
      `Automatic is paused. The broker gave an error: TimeoutError: no answer. ${again}`,
    );
    expect(note('broker_error')).toContain('The broker gave an error. ');
  });

  it('says what happened to your account', () => {
    expect(note('user_viewer')).toContain('Your account could no longer trade.');
    expect(note('user_disabled')).toContain('Your account was turned off.');
  });

  it('shows a reason it does not know as it is', () => {
    expect(note('paused by an admin')).toBe(
      `Automatic is paused. Paused by an admin. ${'To start it again, turn this follow off and on.'}`,
    );
  });
});
