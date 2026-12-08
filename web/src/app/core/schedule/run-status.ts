import { msg } from '../i18n/translate';

/**
 * One word per state for runs and checks (docs/design/vocabulary.md, Status
 * words). Trading runs, data updates, scheduled jobs and health checks come
 * back with different codes (`ok`, `succeeded`, `partial`, `error`...); the
 * admin pages show them through here so a finished run always reads "Done".
 *
 *   <app-status-pill [status]="r.status" [label]="runWord(r.status)" />
 */

const RUN_WORDS: Readonly<Record<string, string>> = {
  ok: msg('Done'),
  succeeded: msg('Done'),
  success: msg('Done'),
  completed: msg('Done'),
  partial: msg('Partly done'),
  failed: msg('Failed'),
  error: msg('Failed'),
  running: msg('Running'),
  queued: msg('Waiting'),
  pending: msg('Waiting'),
  skipped: msg('Skipped'),
  interrupted: msg('Interrupted'),
  cancelled: msg('Cancelled'),
  canceled: msg('Cancelled'),
};

/** "Done", "Partly done", "Failed", "Running", "Skipped"... for a run's status code. */
export function runWord(status: string | null | undefined): string {
  if (!status) return msg('Not run yet');
  const key = status.toLowerCase();
  return RUN_WORDS[key] ?? key.charAt(0).toUpperCase() + key.slice(1).replace(/_/g, ' ');
}

/** A health or readiness check's outcome. */
export type CheckOutcome = 'passed' | 'failed' | 'no_data';

export const CHECK_WORDS: Readonly<Record<CheckOutcome, string>> = {
  passed: msg('Passed'),
  failed: msg('Failed'),
  no_data: msg('Not enough data yet'),
};
