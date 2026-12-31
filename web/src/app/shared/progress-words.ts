import { msg, t } from '../core/i18n/translate';
import type { ProgressStep, StepStatus } from '../core/jobs/progress';

/**
 * Every word the live progress of a job shows, in one place, so phrasing
 * stays the same on every page (docs/design/live-progress.md, section 9).
 * Sentence case, no em dashes. Figures go in mono in the templates.
 */
// Getters, so every read is in the console language of the moment.
export const PROGRESS_WORDS = {
  get lost() {
    return t('Lost contact with the server. Retrying.');
  },
  get tryAgain() {
    return t('Try again');
  },
  get stopping() {
    return t('Stopping after the current step.');
  },
  get notCancellable() {
    return t('This job cannot be stopped part way.');
  },
  get show() {
    return t('Show all steps');
  },
  get hide() {
    return t('Hide steps');
  },
  get timeWent() {
    return t('Where the time went');
  },
  get trialsEmpty() {
    return t('No trial has finished yet. The first one usually takes the longest.');
  },
  /** Next to the overall percent, so a step's own count never reads as the bar's. */
  get overall() {
    return t('overall');
  },
  get stalled() {
    return t('Stalled');
  },
  get runAgain() {
    return t('Cancel and run again');
  },
  status: {
    get done() {
      return t('Done');
    },
    get running() {
      return t('Running');
    },
    get pending() {
      return t('Waiting');
    },
    get failed() {
      return t('Failed');
    },
    get cancelled() {
      return t('Stopped');
    },
    get skipped() {
      return t('Skipped');
    },
  } satisfies Record<StepStatus, string>,
} as const;

const JOB_KINDS: Readonly<Record<string, string>> = {
  lab_run: msg('Lab run'),
  studio_lab_run: msg('Lab run'),
  backtest: msg('Backtest'),
  studio_backtest: msg('Backtest'),
  studio_lockbox: msg('Final check'),
  options_backtest: msg('Options backtest'),
  lab_sweep: msg('Sweep'),
  lab_ensure: msg('Fetching missing data'),
  chart_fetch: msg('Fetching missing data'),
  universe_ensure: msg('Fetching missing data'),
  ingest: msg('Data update'),
  signal_ic: msg('Signal check'),
  raw_trades_fetch: msg('Fetching past trades'),
  factor_tearsheet: msg('Factor tearsheet'),
  factor_values: msg('Factor values'),
  factor_rank_test: msg('Rank test'),
  factor_bench: msg('Factor comparison'),
  ranking_model_train: msg('Training a ranking model'),
  ranking_scores: msg('Ranked list'),
  ranking_explain: msg('Parts of a score'),
  screen_run: msg('Screen'),
  screen_alerts_run: msg('Screen alerts'),
  index_fetch: msg('Fetching an index'),
  lab_verify: msg('Verifying runs'),
  ideas_recheck: msg('Checking ideas'),
  lab_strategy_snapshot: msg('Keeping a copy of the data'),
  model_retrain: msg('Retraining'),
  assistant_research: msg('Assistant research'),
  tick: msg('Trading run'),
  backup: msg('Backup'),
  restore: msg('Restore'),
  calendar_refresh: msg('Calendar refresh'),
  backfill_topup: msg('Backfill top-up'),
};

/** A job kind in plain words: "Lab run", "Data update", "Trading run". */
export function jobKindLabel(kind: string): string {
  const known = JOB_KINDS[kind];
  if (known) return t(known);
  const words = kind.replace(/_/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const LANE_WAITS: Readonly<Record<string, string>> = {
  lake_write: msg('Waiting for the lake writer'),
  // The copy deck's "tick lane", in trader words (UI-09).
  tick: msg('Waiting for the trading run lane'),
};

/** Why a queued job waits, as the server says it (`Job.wait_reason`, REQ-LAB-PAR-7). */
export type WaitReason = 'queue' | 'lab_worker' | 'own_limit' | 'memory' | 'restart';

const REASON_WAITS: Readonly<Record<string, string>> = {
  lab_worker: msg('Waiting for a lab worker'),
  own_limit: msg('Waiting for one of your lab jobs to end'),
  memory: msg('Waiting for the server to free memory'),
  restart: msg('Starts after the update'),
};

/** Reasons a place in line says nothing about. */
const NO_PLACE: ReadonlySet<string> = new Set(['own_limit', 'memory', 'restart']);

/**
 * The line a queued job shows: why it waits and how many jobs are ahead of
 * it, when the server gives them ("Waiting for a lab worker, 2 jobs ahead").
 */
export function queuedText(
  lane: string | null | undefined,
  position?: number | null,
  reason?: WaitReason | string | null,
): string {
  const why = reason ? REASON_WAITS[reason] : undefined;
  const line = t(why || (lane && LANE_WAITS[lane]) || 'Waiting for a worker');
  // Waiting for a person's own job, memory or a restart: a place in line says nothing.
  if (!position || (reason && NO_PLACE.has(reason))) return line;
  if (position === 1) return t('{line}, next in line', { line });
  const ahead = position - 1;
  return ahead === 1
    ? t('{line}, 1 job ahead', { line })
    : t('{line}, {ahead} jobs ahead', { line, ahead });
}

/** "Stop this run" on lab runs, "Cancel job" on everything else. */
export function cancelLabel(kind: string | null | undefined): string {
  return kind === 'lab_run' || kind === 'studio_lab_run' ? t('Stop this run') : t('Cancel job');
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
  if (seconds < 60) return t('under a minute');
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return t('{m} min', { m: minutes });
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? t('{h} h {m} min', { h, m }) : t('{h} h', { h });
}

/** The overall line's time left. "About" carries how rough it is. */
export function overallEtaText(seconds: number): string {
  return seconds < 60
    ? t('under a minute left')
    : t('about {time} left', { time: etaText(seconds) });
}

export function stepEtaText(seconds: number): string {
  return seconds < 60
    ? t('under a minute left in this step')
    : t('about {time} left in this step', { time: etaText(seconds) });
}

/** How long a finished step took: "4 s", "4 min 10 s", "2 h 5 min". */
export function durationText(seconds: number): string {
  const s = Math.round(seconds);
  if (s < 60) return t('{s} s', { s });
  if (s < 3600) {
    const rest = s % 60;
    const m = Math.floor(s / 60);
    return rest ? t('{m} min {s} s', { m, s: rest }) : t('{m} min', { m });
  }
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return m ? t('{h} h {m} min', { h, m }) : t('{h} h', { h });
}

/** The count of a counted step: "7 of 20 trials". Null when it cannot count. */
export function countText(step: Pick<ProgressStep, 'done' | 'total' | 'unit'>): string | null {
  if (step.total == null) return null;
  return t('{done} of {total} {unit}', {
    done: count(step.done),
    total: count(step.total),
    unit: t(plural(step.unit, step.total)),
  });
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
    base = t('{step} of {total}', { step: step.label, total: count(parent.total) });
  }
  const counted = countText(step);
  if (counted) return `${base}: ${counted}`;
  return step.detail ? `${base}, ${step.detail}` : base;
}

/** "Updated 4 s ago", "Updated 2 min ago", "Updated 3 h ago". */
export function updatedText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return t('Updated {s} s ago', { s });
  if (s < 3600) return t('Updated {m} min ago', { m: Math.floor(s / 60) });
  return t('Updated {h} h ago', { h: Math.floor(s / 3600) });
}

const minutes = (seconds: number) => Math.max(1, Math.floor(seconds / 60));
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** "Nothing has moved for 5 min. Day 301 is still running." */
export function stalledText(seconds: number, leaf: ProgressStep | null): string {
  let unit = leaf?.label ?? t('The current step');
  if (leaf?.total != null && leaf.unit) unit = `${capital(t(leaf.unit))} ${count(leaf.done + 1)}`;
  return t('Nothing has moved for {m} min. {unit} is still running.', {
    m: minutes(seconds),
    unit,
  });
}

/**
 * The server marked the job stalled (P49):
 * "Stalled for 31 min in Robustness tests: Out-of-sample test, Simulating: 0 of 14 days.
 *  Cancel it, or run it again."
 */
export function serverStalledText(seconds: number, step: string | null): string {
  const m = minutes(seconds);
  return step
    ? t('Stalled for {m} min in {step}. Cancel it, or run it again.', {
        m,
        step: step.replace(/\.$/, ''),
      })
    : t('Stalled for {m} min. Cancel it, or run it again.', { m });
}

/** The heartbeat stopped: the process running the job may be gone. */
export function goneText(seconds: number): string {
  return t('No word from this job for {m} min. The server may have restarted.', {
    m: minutes(seconds),
  });
}

/** The row under a step whose older finished units were folded away. */
export function prunedText(n: number, unit: string | null | undefined): string {
  return t('and {n} earlier {unit}', { n: count(n), unit: t(plural(unit, n)) });
}

/** What the polite live region says: the task, then the deepest step. Never a percent. */
export function announcement(path: readonly ProgressStep[]): string {
  if (!path.length) return '';
  const top = path[0];
  if (path.length === 1) return stepLine(top);
  const leaf = path[path.length - 1];
  return `${top.label}. ${stepLine(leaf, path[path.length - 2])}`;
}
