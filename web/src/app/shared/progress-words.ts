import { t } from '../core/i18n/translate';
import type { ProgressStep, StepStatus } from '../core/jobs/progress';
import { count, etaText, plural, stepLine } from './job-words';

export * from './job-words';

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

/** "Stop this run" on lab runs, "Cancel job" on everything else. */
export function cancelLabel(kind: string | null | undefined): string {
  return kind === 'lab_run' || kind === 'studio_lab_run' ? t('Stop this run') : t('Cancel job');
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
