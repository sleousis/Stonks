import type {
  CalibrationView,
  ModelVersionView,
  SwapCheckView,
  SwapReportView,
  VersionEventView,
} from '../api/model-versions.service';
import { MISSING, formatDate, formatNumber, formatPercent } from '../core/format/format';
import { msg, t } from '../core/i18n/translate';
import type { PillForm, PillTone } from './ui/status-pill';

/** A swap override needs a reason of at least this many characters (API rule). */
export const SWAP_OVERRIDE_MIN_REASON = 20;

export interface Look {
  label: string;
  tone: PillTone;
  form: PillForm;
}

/** How each version status looks (docs/model-lifecycle.md). */
export const VERSION_LOOKS: Readonly<Record<string, Look>> = {
  live: { label: msg('Model in use'), tone: 'positive', form: 'lamp' },
  candidate: { label: msg('Candidate'), tone: 'info', form: 'lamp' },
  archived: { label: msg('Archived'), tone: 'neutral', form: 'receipt' },
  rejected: { label: msg('Rejected'), tone: 'negative', form: 'receipt' },
  failed: { label: msg('Fit failed'), tone: 'negative', form: 'receipt' },
};

export function versionLook(status: string): Look {
  const look = VERSION_LOOKS[status];
  return look
    ? { ...look, label: t(look.label) }
    : { label: status, tone: 'neutral', form: 'receipt' };
}

/** What each log entry means, in a few words. */
const EVENT_WORDS: Readonly<Record<string, string>> = {
  baseline: msg('First model recorded'),
  candidate: msg('New fit saved as a candidate'),
  swap: msg('Swapped in'),
  reject: msg('Rejected'),
  supersede: msg('Replaced by a newer candidate'),
  fail: msg('Fit failed'),
};

export function eventWords(kind: string): string {
  return EVENT_WORDS[kind] ? t(EVENT_WORDS[kind]) : kind;
}

/**
 * What one log entry means. A swap writes two entries: the model it takes out
 * of use, and the one it puts in. A rollback is the same swap, back to the
 * model the last swap took out (REQ-STRAT-MODEL-19).
 */
export function entryWords(
  e: Pick<VersionEventView, 'kind' | 'from_status' | 'to_status'>,
): string {
  if (e.kind === 'swap' && e.to_status === 'archived') return t('Taken out of use');
  if (e.kind === 'swap' && e.from_status === 'archived') return t('Rolled back to this model');
  return eventWords(e.kind);
}

/** Short hashes of the data and code a fit used (REQ-STRAT-MODEL-16). */
export interface MadeFrom {
  data: string;
  code: string;
  /** Full hashes for a tooltip, or an empty string when nothing is known. */
  full: string;
}

export function madeFrom(v: Pick<ModelVersionView, 'lineage'>): MadeFrom {
  const l = v.lineage;
  const data = l?.data_hash ? l.data_hash.slice(0, 8) : MISSING;
  const sha = l?.git_sha ?? l?.source_hash ?? null;
  const code = sha ? sha.slice(0, 8) + (l?.git_dirty ? '+' : '') : MISSING;
  const full = l
    ? [
        l.data_hash ? t('Data {hash}', { hash: l.data_hash }) : '',
        sha ? t('Code {hash}', { hash: sha }) : '',
      ]
        .filter(Boolean)
        .join('\n')
    : '';
  return { data, code, full };
}

/** Plain names for the swap check (src/stonks/lifecycle/check.py). */
const CHECK_LABELS: Readonly<Record<string, string>> = {
  candidate: msg('Still a candidate'),
  min_days: msg('Test book days'),
  max_drawdown: msg('Test book drawdown'),
  vs_live: msg('Against the model in use'),
};

export interface SwapCheckRow {
  name: string;
  label: string;
  passed: boolean;
  value: string;
  limit: string;
  detail: string;
}

export function swapCheckRow(c: SwapCheckView): SwapCheckRow {
  const pct = (v: number | null, signed = false) =>
    v == null ? MISSING : formatPercent(v, { signed });
  let value = MISSING;
  let limit = MISSING;
  if (c.name === 'min_days') {
    value = formatNumber(c.value, { digits: 0 });
    limit = c.limit == null ? MISSING : `≥ ${formatNumber(c.limit, { digits: 0 })}`;
  } else if (c.name === 'max_drawdown') {
    value = pct(c.value);
    limit = c.limit == null ? MISSING : `≤ ${formatPercent(c.limit)}`;
  } else if (c.name === 'vs_live') {
    // A paired test (roadmap 23.9): the HAC t-statistic of the daily gap.
    value = c.value == null ? MISSING : `t ${formatNumber(c.value, { digits: 2 })}`;
    limit = c.limit == null ? MISSING : `≥ ${formatNumber(c.limit, { digits: 2 })}`;
  }
  return {
    name: c.name,
    label: CHECK_LABELS[c.name] ? t(CHECK_LABELS[c.name]) : c.name,
    passed: c.passed,
    value,
    limit,
    detail: c.detail,
  };
}

/** One version's live calibration, formatted (roadmap 23.9). */
export interface CalibrationRow {
  version: number;
  resolved: string;
  brier: string;
  baseRate: string;
  skill: string;
  ece: string;
  /** Beats always forecasting the base rate (null until resolved). */
  beatsBaseRate: boolean | null;
}

export function calibrationRow(c: CalibrationView): CalibrationRow {
  const num = (v: number | null, digits = 3) => (v == null ? MISSING : formatNumber(v, { digits }));
  return {
    version: c.version,
    resolved: t('{value} of {limit}', {
      value: formatNumber(c.n_resolved, { digits: 0 }),
      limit: formatNumber(c.n_forecasts, { digits: 0 }),
    }),
    brier: num(c.brier),
    baseRate: num(c.brier_base_rate),
    skill: num(c.skill, 2),
    ece: num(c.ece),
    beatsBaseRate: c.skill == null ? null : c.skill > 0,
  };
}

/** "3 Jan 2024 to 2 Jan 2026", or a dash when the fit kept no window. */
export function trainWindow(v: Pick<ModelVersionView, 'train_start' | 'train_end'>): string {
  if (!v.train_start && !v.train_end) return MISSING;
  return t('{start} to {end}', { start: formatDate(v.train_start), end: formatDate(v.train_end) });
}

/** The candidate against the model in use, over the same days. */
export interface BookComparison {
  days: number;
  candidate: number | null;
  live: number | null;
  /** Candidate minus live, or null while either book has no days. */
  gap: number | null;
  drawdown: number | null;
  /** Bar widths in percent of the larger absolute return (0..100). */
  candidateWidth: number;
  liveWidth: number;
}

export function compareBooks(r: SwapReportView): BookComparison {
  const cand = r.candidate_return;
  const live = r.live_return;
  const scale = Math.max(Math.abs(cand ?? 0), Math.abs(live ?? 0));
  const width = (v: number | null) =>
    v == null || scale === 0 ? 0 : Math.round((Math.abs(v) / scale) * 100);
  return {
    days: r.days,
    candidate: cand,
    live,
    gap: cand != null && live != null ? cand - live : null,
    drawdown: r.candidate_drawdown,
    candidateWidth: width(cand),
    liveWidth: width(live),
  };
}

/** Newest first, for the log. */
export function newestFirst(events: readonly VersionEventView[]): VersionEventView[] {
  return [...events].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id);
}
