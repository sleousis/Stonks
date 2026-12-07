import type { ProgressStep, StepStatus } from '../core/jobs/progress';

/**
 * Every word the live progress of a job shows, in one place, so phrasing
 * stays the same on every page (docs/design/live-progress.md, section 9).
 * Sentence case, no em dashes. Figures go in mono in the templates.
 */
export const PROGRESS_WORDS = {
  lost: 'Lost contact with the server. Retrying.',
  tryAgain: 'Try again',
  stopping: 'Stopping after the current step.',
  notCancellable: 'This job cannot be stopped part way.',
  show: 'Show all steps',
  hide: 'Hide steps',
  timeWent: 'Where the time went',
  trialsEmpty: 'No trial has finished yet. The first one usually takes the longest.',
  /** Next to the overall percent, so a step's own count never reads as the bar's. */
  overall: 'overall',
  stalled: 'Stalled',
  runAgain: 'Cancel and run again',
  status: {
    done: 'Done',
    running: 'Running',
    pending: 'Waiting',
    failed: 'Failed',
    cancelled: 'Stopped',
    skipped: 'Skipped',
  } satisfies Record<StepStatus, string>,
} as const;

const JOB_KINDS: Readonly<Record<string, string>> = {
  lab_run: 'Lab run',
  studio_lab_run: 'Lab run',
  backtest: 'Backtest',
  studio_backtest: 'Backtest',
  options_backtest: 'Options backtest',
  lab_sweep: 'Sweep',
  lab_ensure: 'Fetching missing data',
  universe_ensure: 'Fetching missing data',
  ingest: 'Data update',
  signal_ic: 'Signal check',
  factor_tearsheet: 'Factor tearsheet',
  screen_run: 'Screen',
  lab_verify: 'Verifying runs',
  model_retrain: 'Retraining',
  assistant_research: 'Assistant research',
  tick: 'Trading run',
  backup: 'Backup',
  restore: 'Restore',
  calendar_refresh: 'Calendar refresh',
  backfill_topup: 'Backfill top-up',
};

/** A job kind in plain words: "Lab run", "Data update", "Trading run". */
export function jobKindLabel(kind: string): string {
  const known = JOB_KINDS[kind];
  if (known) return known;
  const words = kind.replace(/_/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const LANE_WAITS: Readonly<Record<string, string>> = {
  lake_write: 'Waiting for the lake writer',
  // The copy deck's "tick lane", in trader words (UI-09).
  tick: 'Waiting for the trading run lane',
};

/** The line a queued job shows, with its lane when the server names one. */
export function queuedText(lane: string | null | undefined): string {
  return (lane && LANE_WAITS[lane]) || 'Waiting for a worker';
}

/** "Stop this run" on lab runs, "Cancel job" on everything else. */
export function cancelLabel(kind: string | null | undefined): string {
  return kind === 'lab_run' || kind === 'studio_lab_run' ? 'Stop this run' : 'Cancel job';
}

/** The plural of a unit noun ("trials", "batches", "strategies"); `n` 1 keeps it singular. */
export function plural(unit: string | null | undefined, n?: number): string {
  const word = unit || 'step';
  if (n === 1) return word;
  if (/[^aeiou]y$/.test(word)) return `${word.slice(0, -1)}ies`;
  if (/(s|x|z|ch|sh)$/.test(word)) return `${word}es`;
  return `${word}s`;
}

const count = (n: number) => Math.round(n).toLocaleString('en-US');

/** A whole percent; floors so a running job never reads 100%. */
export function percentText(fraction: number): string {
  const f = Math.min(1, Math.max(0, fraction || 0));
  return `${f >= 1 ? 100 : Math.floor(f * 100)}%`;
}

/** Rounded for people: "under a minute", "42 min", "2 h 10 min". */
export function etaText(seconds: number): string {
  if (seconds < 60) return 'under a minute';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** The overall line's time left. "About" carries how rough it is. */
export function overallEtaText(seconds: number): string {
  return seconds < 60 ? 'under a minute left' : `about ${etaText(seconds)} left`;
}

export function stepEtaText(seconds: number): string {
  return seconds < 60
    ? 'under a minute left in this step'
    : `about ${etaText(seconds)} left in this step`;
}

/** How long a finished step took: "4 s", "4 min 10 s", "2 h 5 min". */
export function durationText(seconds: number): string {
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) {
    const rest = s % 60;
    return rest ? `${Math.floor(s / 60)} min ${rest} s` : `${Math.floor(s / 60)} min`;
  }
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** The count of a counted step: "7 of 20 trials". Null when it cannot count. */
export function countText(step: Pick<ProgressStep, 'done' | 'total' | 'unit'>): string | null {
  if (step.total == null) return null;
  return `${count(step.done)} of ${count(step.total)} ${plural(step.unit, step.total)}`;
}

/**
 * One line of the active path:
 * - counted: "Tuning: 7 of 20 trials";
 * - a numbered child of a counted parent: "Permutation 140 of 1,000";
 * - indeterminate: "Fetching missing data, AAPL.US".
 */
export function stepLine(step: ProgressStep, parent?: ProgressStep | null): string {
  let base = step.label;
  if (parent?.total != null && /\d$/.test(step.label)) {
    base = `${step.label} of ${count(parent.total)}`;
  }
  const counted = countText(step);
  if (counted) return `${base}: ${counted}`;
  return step.detail ? `${base}, ${step.detail}` : base;
}

/** "Updated 4 s ago", "Updated 2 min ago", "Updated 3 h ago". */
export function updatedText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `Updated ${s} s ago`;
  if (s < 3600) return `Updated ${Math.floor(s / 60)} min ago`;
  return `Updated ${Math.floor(s / 3600)} h ago`;
}

const minutes = (seconds: number) => Math.max(1, Math.floor(seconds / 60));
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** "Nothing has moved for 5 min. Day 301 is still running." */
export function stalledText(seconds: number, leaf: ProgressStep | null): string {
  let unit = leaf?.label ?? 'The current step';
  if (leaf?.total != null && leaf.unit) unit = `${capital(leaf.unit)} ${count(leaf.done + 1)}`;
  return `Nothing has moved for ${minutes(seconds)} min. ${unit} is still running.`;
}

/**
 * The server marked the job stalled (P49):
 * "Stalled for 31 min in Robustness tests: Out-of-sample test, Simulating: 0 of 14 days.
 *  Cancel it, or run it again."
 */
export function serverStalledText(seconds: number, step: string | null): string {
  const where = step ? ` in ${step.replace(/\.$/, '')}` : '';
  return `Stalled for ${minutes(seconds)} min${where}. Cancel it, or run it again.`;
}

/** The heartbeat stopped: the process running the job may be gone. */
export function goneText(seconds: number): string {
  return `No word from this job for ${minutes(seconds)} min. The server may have restarted.`;
}

/** The row under a step whose older finished units were folded away. */
export function prunedText(n: number, unit: string | null | undefined): string {
  return `and ${count(n)} earlier ${plural(unit, n)}`;
}

/** What the polite live region says: the task, then the deepest step. Never a percent. */
export function announcement(path: readonly ProgressStep[]): string {
  if (!path.length) return '';
  const top = path[0];
  if (path.length === 1) return stepLine(top);
  const leaf = path[path.length - 1];
  return `${top.label}. ${stepLine(leaf, path[path.length - 2])}`;
}
