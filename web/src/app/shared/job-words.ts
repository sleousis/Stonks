import { msg, t } from '../core/i18n/translate';
import type { ProgressStep } from '../core/jobs/progress';

/**
 * The words the job list in the top bar needs: what a job is, why it waits and
 * how far it is. Kept apart from the rest of a job's words
 * (`progress-words.ts`, which passes these on), because the top bar is part of
 * the first download.
 */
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

/** The plural of a unit noun ("trials", "batches", "strategies"); `n` 1 keeps it singular. */
export function plural(unit: string | null | undefined, n?: number): string {
  const word = unit || 'step';
  if (n === 1) return word;
  if (/[^aeiou]y$/.test(word)) return `${word.slice(0, -1)}ies`;
  if (/(s|x|z|ch|sh)$/.test(word)) return `${word}es`;
  return `${word}s`;
}

export const count = (n: number) => Math.round(n).toLocaleString('en-US');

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
