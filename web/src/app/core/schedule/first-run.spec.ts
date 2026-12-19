import type { ScheduledJobView } from '../../api/models';
import { formatLongDay, formatTime } from '../format/format';
import { firstRunText, nextRunText } from './first-run';

describe('firstRunText (REQ-PORT-PNL-17)', () => {
  const now = Date.parse('2026-12-14T12:00:00Z');
  const at = '2026-12-14T21:15:00Z';
  const jobs = [{ action: 'tick', name: 'tick', next_run_at: at }] as ScheduledJobView[];

  it('names the day and time of the next trading run', () => {
    expect(firstRunText(jobs, false, now)).toBe(
      `Figures start with the first trading run, on ${formatLongDay(new Date(at))} at ${formatTime(at)}.`,
    );
  });

  it('says when no run is planned or none will start', () => {
    expect(firstRunText([], false, now)).toContain('None is scheduled yet');
    expect(firstRunText(jobs, true, now)).toContain('once an admin restarts the scheduler');
  });
});

describe('nextRunText (REQ-FLOW-TEST-9)', () => {
  const now = Date.parse('2026-12-14T12:00:00Z');
  const at = '2026-12-14T21:15:00Z';
  const jobs = [{ action: 'tick', name: 'tick', next_run_at: at }] as ScheduledJobView[];

  it('names the next trading run, or why there is none', () => {
    expect(nextRunText(jobs, false, now)).toBe(
      `The next trading run is on ${formatLongDay(new Date(at))} at ${formatTime(at)}.`,
    );
    expect(nextRunText([], false, now)).toBe('No trading run is scheduled yet.');
    expect(nextRunText(jobs, true, now)).toContain('until an admin restarts the scheduler');
  });
});
