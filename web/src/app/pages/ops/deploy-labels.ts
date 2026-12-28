import type { BrokerInfo, HistoryRecord, VersionView } from '../../api/models';
import type { ConfirmOptions } from '../../core/confirm/confirm.service';
import { msg, t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';
import { isLiveBroker, realMoneyBooksCount } from '../orders/tick-confirm';

/** The deployer's phase in plain words (docs/design/auto-deploy.md section 6). */
const PHASE_WORDS: Readonly<Record<string, string>> = {
  idle: msg('Up to date'),
  waiting_checks: msg('Waiting for checks on main'),
  quiet: msg('Waiting for more merges'),
  deferred: msg('Put off'),
  building: msg('Building the new version'),
  rehearsing: msg('Trying the new version'),
  draining: msg('Preparing to restart'),
  backing_up: msg('Taking a backup'),
  swapping: msg('Restarting'),
  gate: msg('Checking health'),
  rolling_back: msg('Rolling back'),
  failed_down: msg('Stopped after a failed update'),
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
  if (!phase) return t('Unknown');
  const known = PHASE_WORDS[phase];
  if (known) return t(known);
  return phase[0].toUpperCase() + phase.slice(1).replaceAll('_', ' ');
}

export function phaseTone(phase: string | null | undefined): PillTone {
  if (phase === 'idle') return 'positive';
  if (phase === 'failed_down') return 'negative';
  if (phase === 'deferred') return 'warn';
  if (phase && BUSY_PHASES.has(phase)) return 'progress';
  return 'neutral';
}

const RESULTS: Readonly<Record<HistoryRecord['result'], { words: string; tone: PillTone }>> = {
  deployed: { words: msg('Deployed'), tone: 'positive' },
  rolled_back: { words: msg('Rolled back'), tone: 'warn' },
  failed_down: { words: msg('Failed, stopped'), tone: 'negative' },
  deferred: { words: msg('Put off'), tone: 'neutral' },
  skipped: { words: msg('Skipped'), tone: 'warn' },
  superseded: { words: msg('Superseded'), tone: 'neutral' },
  no_runtime_change: { words: msg('Docs only'), tone: 'neutral' },
  aborted: { words: msg('Aborted'), tone: 'negative' },
};

export function resultWords(result: HistoryRecord['result']): string {
  const words = RESULTS[result]?.words;
  return words ? t(words) : result;
}

export function resultTone(result: HistoryRecord['result']): PillTone {
  return RESULTS[result]?.tone ?? 'neutral';
}

/** "#112 Faster ticks (abc1234)", or the short sha alone. A sha always comes with its PR. */
export function releaseText(
  ref: { sha: string; pr?: number | null; title?: string | null } | null | undefined,
): string {
  if (!ref) return t('None');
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
  pause: msg('Pause'),
  resume: msg('Resume'),
  deploy_now: msg('Deploy now'),
  rollback: msg('Roll back'),
  restart: msg('Restart'),
};

/** Restarts and manual rollbacks are in the history too; they are not deploys. */
export const KIND_WORDS: Readonly<Record<string, string>> = {
  deploy: '',
  restart: msg('Restart'),
  rollback: msg('Roll back'),
};

/**
 * What a restart does to live orders, for the Deploy now, Resume and Roll
 * back confirmations (OPS-XC-7). Real money is named with its portfolio
 * count. The drain waits while a trading run is running or due and while
 * approved tickets wait in a submit window, so no live order is lost or
 * sent twice.
 */
export function liveImpactLine(broker: BrokerInfo | null): string {
  if (!broker || broker.trades_real_money === null) {
    return t(
      'Could not read whether a portfolio trades real money. The restart still waits for trading runs and approved tickets.',
    );
  }
  const books = broker.real_money_books ?? 0;
  if (!isLiveBroker(broker)) {
    return t('No portfolio trades real money, so no live order is affected.');
  }
  const who =
    books === 1
      ? t('Real money: 1 portfolio trades live.')
      : books > 1
        ? t('Real money: {n} portfolios trade live.', { n: books })
        : t('Real money: the broker is a live account.');
  return `${who} ${t(
    'The restart waits while a trading run is running or due and while approved tickets wait to be sent, so no live order is lost or sent twice.',
  )}`;
}

/** `options` with what the restart does to live orders, and the LIVE stamp when real money trades. */
export function withLiveImpact(options: ConfirmOptions, broker: BrokerInfo | null): ConfirmOptions {
  return {
    ...options,
    message: `${options.message} ${liveImpactLine(broker)}`,
    ...(restartTouchesLive(broker)
      ? {
          ticket: {
            kind: t('Restart'),
            live: true,
            lines: [
              {
                label: t('Real-money portfolios'),
                value: broker ? realMoneyBooksCount(broker) : '0',
              },
            ],
          },
        }
      : {}),
  };
}

/** True when a restart can touch real money: a live broker, a real-money portfolio or no answer. */
export function restartTouchesLive(broker: BrokerInfo | null): boolean {
  return broker !== null && isLiveBroker(broker);
}
