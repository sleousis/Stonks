import type { ScheduledJobView } from '../../api/models';
import { formatLongDay, formatTime } from '../format/format';
import { t } from '../i18n/translate';
import { nextTradingRun } from './job-labels';

/**
 * When a portfolio with no history gets its first figures, in one sentence
 * (REQ-PORT-PNL-17): the next scheduled trading run by day and time, or why
 * there is none to name.
 */
export function firstRunText(
  jobs: readonly ScheduledJobView[],
  schedulerStopped: boolean,
  now = Date.now(),
): string {
  if (schedulerStopped) {
    return t('Figures start with the first trading run, once an admin restarts the scheduler.');
  }
  const at = nextTradingRun(jobs, now)?.next_run_at;
  if (!at) return t('Figures start with the first trading run. None is scheduled yet.');
  return t('Figures start with the first trading run, on {day} at {time}.', {
    day: formatLongDay(new Date(at)),
    time: formatTime(at),
  });
}

/** When the next trading run is, in one sentence, or why there is none to name. */
export function nextRunText(
  jobs: readonly ScheduledJobView[],
  schedulerStopped: boolean,
  now = Date.now(),
): string {
  if (schedulerStopped) {
    return t('Trading runs are stopped until an admin restarts the scheduler.');
  }
  const at = nextTradingRun(jobs, now)?.next_run_at;
  if (!at) return t('No trading run is scheduled yet.');
  return t('The next trading run is on {day} at {time}.', {
    day: formatLongDay(new Date(at)),
    time: formatTime(at),
  });
}
