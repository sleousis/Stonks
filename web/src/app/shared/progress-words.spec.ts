import {
  PROGRESS_WORDS,
  announcement,
  cancelLabel,
  etaText,
  durationText,
  jobKindLabel,
  goneText,
  overallEtaText,
  percentText,
  plural,
  prunedText,
  queuedText,
  serverStalledText,
  stalledText,
  stepEtaText,
  stepLine,
  updatedText,
} from './progress-words';

describe('progress words', () => {
  it('says where a stalled job stopped', () => {
    expect(serverStalledText(31 * 60, 'Tuning: 3 of 20 trials.')).toBe(
      'Stalled for 31 min in Tuning: 3 of 20 trials. Cancel it, or run it again.',
    );
    expect(serverStalledText(10, null)).toBe('Stalled for 1 min. Cancel it, or run it again.');
  });

  it('makes unit plurals', () => {
    expect(plural('trial')).toBe('trials');
    expect(plural('day')).toBe('days');
    expect(plural('batch')).toBe('batches');
    expect(plural('strategy')).toBe('strategies');
    expect(plural('trial', 1)).toBe('trial');
    expect(plural(null)).toBe('steps');
  });

  it('writes the percent as a whole figure', () => {
    expect(percentText(0.42)).toBe('42%');
    expect(percentText(0)).toBe('0%');
    expect(percentText(1)).toBe('100%');
    // A run that is nearly done never reads 100% before it ends.
    expect(percentText(0.996)).toBe('99%');
  });

  it('rounds an ETA for people, never a seconds countdown', () => {
    expect(etaText(20)).toBe('under a minute');
    expect(etaText(61)).toBe('1 min');
    expect(etaText(42 * 60 + 10)).toBe('42 min');
    expect(etaText(2 * 3600 + 10 * 60)).toBe('2 h 10 min');
    expect(etaText(3 * 3600)).toBe('3 h');
    expect(overallEtaText(7800)).toBe('about 2 h 10 min left');
    expect(overallEtaText(30)).toBe('under a minute left');
    expect(stepEtaText(600)).toBe('about 10 min left in this step');
  });

  it('writes a duration for the finished tree', () => {
    expect(durationText(4)).toBe('4 s');
    expect(durationText(250)).toBe('4 min 10 s');
    expect(durationText(3600 * 2 + 60 * 5)).toBe('2 h 5 min');
  });

  it('writes a counted step, a running child and an indeterminate step', () => {
    expect(
      stepLine({ key: 'tuning', label: 'Tuning', done: 7, total: 20, unit: 'trial', detail: null }),
    ).toBe('Tuning: 7 of 20 trials');
    expect(
      stepLine(
        { key: 'permutation-140', label: 'Permutation 140', done: 0, total: null, unit: null },
        { key: 'test-permutation', label: 'Permutation test', done: 139, total: 1000 },
      ),
    ).toBe('Permutation 140 of 1,000');
    expect(
      stepLine({
        key: 'ensure',
        label: 'Fetching missing data',
        done: 0,
        total: null,
        unit: null,
        detail: 'AAPL.US',
      }),
    ).toBe('Fetching missing data, AAPL.US');
  });

  it('says how long ago something moved', () => {
    expect(updatedText(4)).toBe('Updated 4 s ago');
    expect(updatedText(0)).toBe('Updated 0 s ago');
    expect(updatedText(130)).toBe('Updated 2 min ago');
    expect(updatedText(2 * 3600 + 5)).toBe('Updated 2 h ago');
  });

  it('names the stalled unit and the silent server', () => {
    expect(
      stalledText(300, {
        key: 'simulating',
        label: 'Simulating',
        done: 300,
        total: 2000,
        unit: 'day',
      }),
    ).toBe('Nothing has moved for 5 min. Day 301 is still running.');
    expect(stalledText(180, { key: 'trial-6', label: 'Trial 7', done: 0, total: null })).toBe(
      'Nothing has moved for 3 min. Trial 7 is still running.',
    );
    expect(goneText(125)).toBe('No word from this job for 2 min. The server may have restarted.');
  });

  it('keeps the fixed strings of the copy deck', () => {
    expect(PROGRESS_WORDS.lost).toBe('Lost contact with the server. Retrying.');
    expect(PROGRESS_WORDS.stopping).toBe('Stopping after the current step.');
    expect(PROGRESS_WORDS.notCancellable).toBe('This job cannot be stopped part way.');
    expect(PROGRESS_WORDS.show).toBe('Show all steps');
    expect(PROGRESS_WORDS.hide).toBe('Hide steps');
    expect(PROGRESS_WORDS.timeWent).toBe('Where the time went');
    expect(PROGRESS_WORDS.trialsEmpty).toBe(
      'No trial has finished yet. The first one usually takes the longest.',
    );
    expect(PROGRESS_WORDS.status).toEqual({
      done: 'Done',
      running: 'Running',
      pending: 'Waiting',
      failed: 'Failed',
      cancelled: 'Stopped',
      skipped: 'Skipped',
    });
    expect(cancelLabel('lab_run')).toBe('Stop this run');
    expect(cancelLabel('studio_lab_run')).toBe('Stop this run');
    expect(cancelLabel('backtest')).toBe('Cancel job');
    expect(prunedText(12, 'trial')).toBe('and 12 earlier trials');
    expect(queuedText(null)).toBe('Waiting for a worker');
    expect(queuedText('lake_write')).toBe('Waiting for the lake writer');
    expect(queuedText(null, 1)).toBe('Waiting for a worker, next in line');
    expect(queuedText(null, 2)).toBe('Waiting for a worker, 1 job ahead');
    expect(queuedText('lake_write', 3, 'queue')).toBe('Waiting for the lake writer, 2 jobs ahead');
    expect(queuedText('tick')).toBe('Waiting for the trading run lane');
  });

  it('says why a queued lab job waits and its place in line (REQ-LAB-PAR-7)', () => {
    expect(queuedText(null, 3, 'lab_worker')).toBe('Waiting for a lab worker, 2 jobs ahead');
    expect(queuedText(null, 1, 'lab_worker')).toBe('Waiting for a lab worker, next in line');
    expect(queuedText(null, 2, 'own_limit')).toBe('Waiting for one of your lab jobs to end');
    expect(queuedText(null, 2, 'memory')).toBe('Waiting for the server to free memory');
    expect(queuedText(null, null, 'restart')).toBe('Starts after the update');
  });

  it('announces the task and the deepest step, never a percent', () => {
    expect(
      announcement([
        { key: 'survival', label: 'Robustness tests', done: 1, total: null },
        {
          key: 'permutation',
          label: 'Permutation test',
          done: 140,
          total: 1000,
          unit: 'permutation',
        },
      ]),
    ).toBe('Robustness tests. Permutation test: 140 of 1,000 permutations');
    expect(announcement([{ key: 'data', label: 'Loading data', done: 0, total: null }])).toBe(
      'Loading data',
    );
    expect(announcement([])).toBe('');
  });
  it('names every job kind in plain words', () => {
    expect(jobKindLabel('lab_run')).toBe('Lab run');
    expect(jobKindLabel('ingest')).toBe('Data update');
    expect(jobKindLabel('tick')).toBe('Trading run');
    expect(jobKindLabel('universe_refresh_rule')).toBe('Universe refresh rule');
  });
});
