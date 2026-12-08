// Words, tones and figures for System > Platform (platform.page.ts). Pure
// functions over the API's PlatformView, so the page stays a template.

import type { PlatformContainer, PlatformPart, PlatformView } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';

export type PartState = PlatformPart['state'];

/** A part's state in words. */
export const STATE_WORDS: Record<PartState, string> = {
  up: msg('Working'),
  degraded: msg('Needs a look'),
  down: msg('Down'),
  off: msg('Not set up'),
  unknown: msg('No reading'),
};

export const STATE_TONE: Record<PartState, PillTone> = {
  up: 'positive',
  degraded: 'warn',
  down: 'negative',
  off: 'neutral',
  unknown: 'neutral',
};

/** The part names the monitor sends, in the console's words. */
const PART_WORDS: Record<string, string> = {
  containers: msg('Containers'),
  resources: msg('Server resources'),
  model_server: msg('AI model server'),
  updates: msg('Updates'),
  monitoring: msg('Monitoring'),
};

export function partName(part: PlatformPart): string {
  const words = PART_WORDS[part.key];
  return words ? t(words) : part.name;
}

/** Worst first, so a problem is the first thing read. */
const ORDER: Record<PartState, number> = { down: 0, degraded: 1, unknown: 2, up: 3, off: 4 };

export function sortedParts(parts: readonly PlatformPart[]): PlatformPart[] {
  return [...parts].sort((a, b) => ORDER[a.state] - ORDER[b.state]);
}

/** Why the monitor cannot be read, and what to do. */
export function awayWords(view: PlatformView): { title: string; message: string } {
  switch (view.setup) {
    case 'not_set_up':
      return {
        title: t('The platform monitor is not connected'),
        message: t(
          'Set STONKS_MONITOR_TOKEN for the app, the same token the monitor uses, then restart the app.',
        ),
      };
    case 'refused':
      return {
        title: t('The platform monitor refused the app'),
        message: t('The app and the monitor use different tokens. Give both the same one.'),
      };
    default:
      return {
        title: t('The platform monitor does not answer'),
        message: t(
          'It may be stopped or starting. Its fallback page on the tailnet works while the app is down.',
        ),
      };
  }
}

/** "42 %" or "–". */
export function pct(value: number | null | undefined): string {
  return value == null ? '–' : `${formatNumber(value, { digits: 0 })} %`;
}

/** "9.5 GB" or "–". */
export function gb(value: number | null | undefined): string {
  return value == null ? '–' : `${formatNumber(value, { digits: 1, fixed: true })} GB`;
}

/** Megabytes as "512 MB" or "2.1 GB". */
export function mb(value: number | null | undefined): string {
  if (value == null) return '–';
  return value >= 1024 ? gb(value / 1024) : `${formatNumber(value, { digits: 0 })} MB`;
}

/** Bytes a second as "1.2 MB/s". */
export function rate(value: number | null | undefined): string {
  if (value == null) return '–';
  if (value < 1024) return `${formatNumber(value, { digits: 0 })} B/s`;
  if (value < 1024 ** 2) return `${formatNumber(value / 1024, { digits: 0 })} KB/s`;
  return `${formatNumber(value / 1024 ** 2, { digits: 1, fixed: true })} MB/s`;
}

/** Clock skew as "+0.42 s"; warn from 2 s, as the monitor does. */
export function skew(value: number | null | undefined): { text: string; warn: boolean } {
  if (value == null) return { text: '–', warn: false };
  const text = `${value > 0 ? '+' : ''}${formatNumber(value, { digits: 2, fixed: true })} s`;
  return { text, warn: Math.abs(value) >= 2 };
}

/** A container's state and health in one pill. */
export function serviceState(row: PlatformContainer): { label: string; tone: PillTone } {
  if (row.ooms_recent > 0) return { label: t('Out of memory'), tone: 'negative' };
  if (row.state !== 'running') return { label: t('Stopped'), tone: 'negative' };
  if (row.health === 'unhealthy') return { label: t('Unhealthy'), tone: 'negative' };
  if (row.crashes_recent > 0) return { label: t('Restarting'), tone: 'warn' };
  if (row.health === 'starting') return { label: t('Starting'), tone: 'progress' };
  return { label: t('Running'), tone: 'positive' };
}

/** RAM as "2.0 GB of 14.0 GB". */
export function memory(row: PlatformContainer): string {
  if (row.mem_mb == null) return '–';
  return row.mem_limit_mb
    ? t('{used} of {limit}', { used: mb(row.mem_mb), limit: mb(row.mem_limit_mb) })
    : mb(row.mem_mb);
}

/** Network traffic as "1 KB/s in, 2 KB/s out". */
export function network(row: PlatformContainer): string {
  return t('{rx} in, {tx} out', { rx: rate(row.net_rx_per_s), tx: rate(row.net_tx_per_s) });
}

/** Disk traffic as "0 B/s read, 2 KB/s written". */
export function disk(row: PlatformContainer): string {
  return t('{r} read, {w} written', { r: rate(row.blk_read_per_s), w: rate(row.blk_write_per_s) });
}

/** Errors in the monitor's last 5 minutes, over every watched log file. */
export function errorTotal(view: PlatformView): number {
  return view.log_files.reduce((sum, f) => sum + f.errors, 0);
}
