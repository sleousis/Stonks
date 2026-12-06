import type { BackfillPhaseView, BackfillStatusView } from '../../api/models';
import {
  phaseEta,
  phaseEtaDays,
  phaseIsFree,
  phaseProgress,
  phaseZeroNote,
  shortPhaseTitle,
} from './backfill-state';

const PHASE: BackfillPhaseView = {
  phase: 'prices',
  title: 'Daily prices',
  listed: true,
  done: 900,
  failed: 2,
  retry: 1,
  remaining: 97,
  calls: 1200,
  rows: 2_000_000,
  calls_left: 97,
};
const RUNNING = { state: 'running', phases: [PHASE] } as unknown as BackfillStatusView;
const phase = (over: Partial<BackfillPhaseView> = {}): BackfillPhaseView => ({ ...PHASE, ...over });

describe('backfill phase table', () => {
  it('names a phase in a few words; the long name goes to the detail', () => {
    expect(shortPhaseTitle('Identifiers (ISIN, CUSIP, CIK, FIGI, LEI)')).toBe('Identifiers');
    expect(shortPhaseTitle('SEC filings, insider trades and 13F holdings (free)')).toBe(
      'SEC filings',
    );
    expect(shortPhaseTitle('Stock borrow rates, daily (free)')).toBe('Stock borrow rates');
    expect(shortPhaseTitle('Daily history')).toBe('Daily history');
  });

  it('marks the free phases', () => {
    expect(phaseIsFree('DeFi TVL per chain, daily (free)')).toBe(true);
    expect(phaseIsFree('Daily history')).toBe(false);
  });

  it('reads progress as the share of parts finished, none before listing', () => {
    // 900 done, 2 failed, 1 to retry, 97 left: 902 of 1,000 finished.
    expect(phaseProgress(phase())).toBeCloseTo(0.902);
    expect(phaseProgress(phase({ listed: false }))).toBeNull();
    expect(phaseProgress(phase({ done: 0, failed: 0, retry: 0, remaining: 0 }))).toBe(1);
  });

  it('turns the calls left into days at the daily budget', () => {
    expect(phaseEtaDays(phase({ calls_left: 12_500 }), 5000)).toBe(2.5);
    expect(phaseEtaDays(phase({ calls_left: null }), 5000)).toBeNull();
    expect(phaseEtaDays(phase(), 0)).toBeNull();
    expect(phaseEta(phase({ calls_left: 12_500 }), 5000)).toBe('About 3 days');
    expect(phaseEta(phase({ calls_left: 97 }), 5000)).toBe('Under a day');
    expect(phaseEta(phase({ remaining: 0, retry: 0, calls_left: 0 }), 5000)).toBe('Done');
    expect(phaseEta(phase({ listed: false, calls_left: null }), 5000)).toBe('–');
  });

  it('says why every count is zero, from the state', () => {
    expect(phaseZeroNote({ ...RUNNING, state: 'off' })).toBe(
      'Nothing has run here yet: the backfill is off in the app on this server.',
    );
    expect(phaseZeroNote({ ...RUNNING, state: 'idle' })).toBe(
      'Not started yet: each phase lists its parts when the backfill first runs.',
    );
    expect(phaseZeroNote({ ...RUNNING, state: 'running' })).toBe(
      'Starting: each phase lists its parts as the backfill reaches it.',
    );
  });
});
