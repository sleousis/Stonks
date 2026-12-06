import type { HistoryRecord, VersionView } from '../../api/models';
import type { PillTone } from '../../shared/ui/status-pill';

/** The deployer's phase in plain words (docs/design/auto-deploy.md section 6). */
const PHASE_WORDS: Readonly<Record<string, string>> = {
  idle: 'Up to date',
  waiting_checks: 'Waiting for checks on main',
  quiet: 'Waiting for more merges',
  deferred: 'Put off',
  building: 'Building the new version',
  rehearsing: 'Trying the new version',
  draining: 'Preparing to restart',
  backing_up: 'Taking a backup',
  swapping: 'Restarting',
  gate: 'Checking health',
  rolling_back: 'Rolling back',
  failed_down: 'Stopped after a failed update',
};

/** Phases where an update is under way: Deploy now and Roll back wait. */
export const BUSY_PHASES: ReadonlySet<string> = new Set([
  'building',
  'rehearsing',
  'draining',
  'backing_up',
  'swapping',
  'gate',
  'rolling_back',
]);

export function phaseWords(phase: string | null | undefined): string {
  if (!phase) return 'Unknown';
  return PHASE_WORDS[phase] ?? phase[0].toUpperCase() + phase.slice(1).replaceAll('_', ' ');
}

export function phaseTone(phase: string | null | undefined): PillTone {
  if (phase === 'idle') return 'positive';
  if (phase === 'failed_down') return 'negative';
  if (phase === 'deferred') return 'warn';
  if (phase && BUSY_PHASES.has(phase)) return 'progress';
  return 'neutral';
}

const RESULTS: Readonly<Record<HistoryRecord['result'], { words: string; tone: PillTone }>> = {
  deployed: { words: 'Deployed', tone: 'positive' },
  rolled_back: { words: 'Rolled back', tone: 'warn' },
  failed_down: { words: 'Failed, stopped', tone: 'negative' },
  deferred: { words: 'Put off', tone: 'neutral' },
  skipped: { words: 'Skipped', tone: 'warn' },
  superseded: { words: 'Superseded', tone: 'neutral' },
  no_runtime_change: { words: 'Docs only', tone: 'neutral' },
  aborted: { words: 'Aborted', tone: 'negative' },
};

export function resultWords(result: HistoryRecord['result']): string {
  return RESULTS[result]?.words ?? result;
}

export function resultTone(result: HistoryRecord['result']): PillTone {
  return RESULTS[result]?.tone ?? 'neutral';
}

/** "#112 Faster ticks (abc1234)", or the short sha alone. A sha always comes with its PR. */
export function releaseText(
  ref: { sha: string; pr?: number | null; title?: string | null } | null | undefined,
): string {
  if (!ref) return 'None';
  const short = ref.sha.slice(0, 7);
  const pr = ref.pr ? `#${ref.pr}` : '';
  const title = ref.title ? ` ${ref.title}` : '';
  return pr ? `${pr}${title} (${short})` : `${short}${title}`;
}

/** "Stonks 1.0.0 · abc1234 (#112)" for the footer and the Health page. */
export function versionText(v: VersionView | null | undefined): string {
  if (!v) return '';
  const parts = [`Stonks ${v.version}`];
  if (v.short_sha) parts.push(v.pr ? `${v.short_sha} (#${v.pr})` : v.short_sha);
  return parts.join(' · ');
}

/** A duration in seconds as "45 s", "12 min", "3.5 h", or a dash. */
export function secondsText(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return '–';
  if (seconds < 60) return `${Math.round(seconds)} s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  const hours = seconds / 3600;
  return `${hours < 10 ? hours.toFixed(1) : Math.round(hours)} h`;
}

/** The console's and the CLI's commands in words. */
export const COMMAND_WORDS: Readonly<Record<string, string>> = {
  pause: 'Pause',
  resume: 'Resume',
  deploy_now: 'Deploy now',
  rollback: 'Roll back',
  restart: 'Restart',
};

/** Restarts and manual rollbacks are in the history too; they are not deploys. */
export const KIND_WORDS: Readonly<Record<string, string>> = {
  deploy: '',
  restart: 'Restart',
  rollback: 'Roll back',
};
