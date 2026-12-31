import type { ParameterInfo } from '../../api/models';
import { MISSING, activeFormat, formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { rankingParam } from '../ranking-param';

/**
 * Pure helpers for the lab's trials view (docs/design/live-progress.md,
 * section 5): setting labels, values a person can read (1.4%, 2.78x, On),
 * where a value sits in its search range, the order of the rows and the
 * note when the scores cannot be told apart.
 */

/** The parts of a trial the view reads (the live and the ledger shapes both fit). */
export interface TrialRow {
  trial_index: number;
  params: Readonly<Record<string, unknown>>;
  score?: number | null;
  n_trades?: number | null;
  status: 'ok' | 'failed';
}

/** A run's trials with what the server says about them. */
export interface TrialsData {
  trials: readonly TrialRow[];
  best_index?: number | null;
  objective?: string | null;
  objective_label?: string | null;
  parameters?: readonly ParameterInfo[];
  tuned?: readonly string[];
  fixed?: Readonly<Record<string, unknown>>;
  score_note?: ScoreNote | null;
}

export type ScoreNote = 'no_trades' | 'some_no_trades' | 'all_zero' | 'all_equal';

/**
 * What a row is called. The lab page says trial (docs/design/vocabulary.md:
 * a trial is one setting the search tried); Lab history keeps "trial" for
 * On trial and says "setting tried" instead.
 */
export interface TrialWords {
  /** The first column's header. */
  head: string;
  /** A row's name: "Trial 7", "No. 7". */
  name(n: number): string;
  /** A row in a sentence: "trial 7", "No. 7". */
  ref(n: number): string;
  /** "this trial". */
  self: string;
  /** "every trial". */
  every: string;
  /** "trials", after a count. */
  many: string;
  /** The outcome column's header. */
  outcome: string;
}

/** In the console language: each word is read through t() when it is used. */
export const TRIAL_WORDS: TrialWords = {
  get head() {
    return t('Trial');
  },
  name: (n) => t('Trial {n}', { n }),
  ref: (n) => t('trial {n}', { n }),
  get self() {
    return t('this trial');
  },
  get every() {
    return t('every trial');
  },
  get many() {
    return t('trials');
  },
  get outcome() {
    return t('Outcome');
  },
};

export const TRIED_WORDS: TrialWords = {
  get head() {
    return t('No.');
  },
  name: (n) => t('No. {n}', { n }),
  ref: (n) => t('No. {n}', { n }),
  get self() {
    return t('this setting');
  },
  get every() {
    return t('every setting tried');
  },
  get many() {
    return t('settings tried');
  },
  get outcome() {
    return t('Ran');
  },
};

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// ---- labels ----------------------------------------------------------------

/** Short names kept upper case in labels; `rr` is reward over risk. */
const ACRONYMS: Readonly<Record<string, string>> = {
  rr: 'R:R',
  rs: 'RS',
  atr: 'ATR',
  ema: 'EMA',
  sma: 'SMA',
  vix: 'VIX',
  '1r': '1R',
  '52w': '52 week',
};

/** Words spelled out in labels. */
const WORDS: Readonly<Record<string, string>> = { vol: 'volume' };

/** A setting's name in words: `min_rr` reads "Min R:R", `vol_mult` "Volume mult". */
export function settingLabel(name: string): string {
  const words = name
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((w) => {
      const lower = w.toLowerCase();
      if (ACRONYMS[lower]) return ACRONYMS[lower];
      const numbered = /^(sma|ema|atr)(\d+)$/.exec(lower);
      if (numbered) return numbered[1].toUpperCase() + numbered[2];
      return WORDS[lower] ?? lower;
    });
  if (!words.length) return name;
  words[0] = words[0].charAt(0).toUpperCase() + words[0].slice(1);
  return words.join(' ');
}

// ---- values ------------------------------------------------------------------

/** A value as it shows: text, a list of tags, or a ticker. */
export interface SettingText {
  text: string;
  /** A comma list split into one tag per item. */
  tags?: string[];
  /** Set in the ticker face (the tags too, when they are tickers). */
  ticker?: boolean;
  /** Nothing set: the text is the en dash. */
  empty?: boolean;
}

/** The significant digits a plain decimal shows by default. */
export const BASE_DIGITS = 3;
const MAX_DIGITS = 7;
const TICKER = /^[A-Z0-9^][A-Z0-9^-]*\.[A-Z]{1,6}$/;

/**
 * A setting's value as a person reads it. Booleans read On or Off,
 * fractions a percent with at most one decimal, multiples a figure and an
 * x, other decimals `digits` significant digits (100 or more as a whole
 * number), comma lists tags and tickers the ticker face. `digits` above 3
 * adds that many decimals more to every kind (see `columnDigits`).
 */
export function formatSetting(
  value: unknown,
  param?: Pick<ParameterInfo, 'kind' | 'unit'> | null,
  digits = BASE_DIGITS,
): SettingText {
  if (value === null || value === undefined || value === '') return { text: MISSING, empty: true };
  if (typeof value === 'boolean') return { text: value ? t('On') : t('Off') };
  if (typeof value === 'number') return { text: numberText(value, param, digits) };
  if (typeof value === 'string') {
    const ranking = rankingParam(value);
    if (ranking) return { text: ranking };
    const parts = value
      .split(',')
      .map((p) => p.trim())
      .filter(Boolean);
    if (parts.length > 1) {
      const tickers = parts.every((p) => TICKER.test(p));
      return tickers
        ? { text: parts.join(', '), tags: parts, ticker: true }
        : { text: parts.join(', '), tags: parts.map(wordText) };
    }
    if (parts.length === 0) return { text: MISSING, empty: true };
    if (TICKER.test(parts[0])) return { text: parts[0], ticker: true };
    return { text: wordText(parts[0]) };
  }
  return { text: JSON.stringify(value) };
}

/** The value as one line of text (tags joined), for screen readers and titles. */
export function settingText(
  value: unknown,
  param?: Pick<ParameterInfo, 'kind' | 'unit'> | null,
  digits = BASE_DIGITS,
): string {
  return formatSetting(value, param, digits).text;
}

function numberText(
  value: number,
  param: Pick<ParameterInfo, 'kind' | 'unit'> | null | undefined,
  digits: number,
): string {
  if (!Number.isFinite(value)) return MISSING;
  const extra = Math.max(0, digits - BASE_DIGITS);
  const unit = param?.unit ?? null;
  if (unit === 'fraction') return `${fixed(value * 100, 1 + extra)}%`;
  if (param?.kind === 'int' || (Number.isInteger(value) && unit !== 'times')) {
    return formatNumber(value, { digits: 0 });
  }
  const text = Math.abs(value) >= 100 ? fixed(value, extra) : significant(value, digits);
  return unit === 'times' ? `${text}x` : text;
}

/** At most `decimals` decimals, trailing zeros dropped. */
function fixed(value: number, decimals: number): string {
  return new Intl.NumberFormat(activeFormat().locale, { maximumFractionDigits: decimals }).format(
    value,
  );
}

function significant(value: number, digits: number): string {
  return new Intl.NumberFormat(activeFormat().locale, {
    maximumSignificantDigits: digits,
  }).format(value);
}

/** `range_breakout` reads "Range breakout"; other text is kept. */
function wordText(word: string): string {
  if (!/^[a-z][a-z0-9_]*$/.test(word)) return word;
  const spaced = word.replace(/_/g, ' ');
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/**
 * The digits a column needs so that values that differ never look the
 * same: 3, or more while two different numbers would read alike.
 */
export function columnDigits(
  values: readonly unknown[],
  param?: Pick<ParameterInfo, 'kind' | 'unit'> | null,
): number {
  const numbers = [...new Set(values.filter((v): v is number => typeof v === 'number'))];
  for (let digits = BASE_DIGITS; digits < MAX_DIGITS; digits++) {
    const texts = new Set(numbers.map((v) => numberText(v, param, digits)));
    if (texts.size === numbers.length) return digits;
  }
  return MAX_DIGITS;
}

// ---- the search range ----------------------------------------------------------

function numericBounds(param?: Pick<ParameterInfo, 'bounds'> | null): [number, number] | null {
  const b = param?.bounds;
  if (!Array.isArray(b) || b.length !== 2) return null;
  const [lo, hi] = b;
  if (typeof lo !== 'number' || typeof hi !== 'number' || !(hi > lo)) return null;
  return [lo, hi];
}

/** Where `value` sits in its search range, 0 (low) to 1 (high); null without numeric bounds. */
export function rangePosition(
  value: unknown,
  param?: Pick<ParameterInfo, 'bounds'> | null,
): number | null {
  const bounds = numericBounds(param);
  if (!bounds || typeof value !== 'number' || !Number.isFinite(value)) return null;
  const [lo, hi] = bounds;
  return Math.min(1, Math.max(0, (value - lo) / (hi - lo)));
}

/** The position in words, by thirds, for screen readers. */
export function rangeWords(position: number | null): string {
  if (position === null) return '';
  if (position < 1 / 3) return t('near the low end');
  if (position > 2 / 3) return t('near the high end');
  return t('mid range');
}

/** "Searched 15 to 65 sessions", or '' when the setting has no numeric range. */
export function searchedText(param?: ParameterInfo | null): string {
  const bounds = numericBounds(param);
  if (!param || !bounds) return '';
  const [lo, hi] = bounds.map((b) => settingText(b, param));
  if (param.unit === 'sessions')
    return t('Searched {low} to {high} sessions.', { low: lo, high: hi });
  if (param.unit === 'days') return t('Searched {low} to {high} days.', { low: lo, high: hi });
  return t('Searched {low} to {high}.', { low: lo, high: hi });
}

// ---- groups -------------------------------------------------------------------------

export interface SettingGroup {
  label: string;
  names: string[];
}

const NO_GROUP = msg('Settings');

/**
 * `names` by area, in the order the strategy declares its settings; names
 * the spec does not know, or with no area, go under "Settings" last.
 */
export function settingGroups(
  names: readonly string[],
  params: readonly ParameterInfo[] = [],
): SettingGroup[] {
  const wanted = new Set(names);
  const groups = new Map<string, string[]>();
  const add = (label: string, name: string) => {
    const list = groups.get(label) ?? [];
    list.push(name);
    groups.set(label, list);
  };
  const known = new Set<string>();
  for (const p of params) {
    if (!wanted.has(p.name)) continue;
    known.add(p.name);
    if (p.group) add(p.group, p.name);
  }
  for (const p of params) if (wanted.has(p.name) && !p.group) add(NO_GROUP, p.name);
  for (const name of names) if (!known.has(name)) add(NO_GROUP, name);
  const ordered = [...groups.entries()].filter(([label]) => label !== NO_GROUP);
  const rest = groups.get(NO_GROUP);
  if (rest) ordered.push([NO_GROUP, rest]);
  return ordered.map(([label, list]) => ({ label, names: list }));
}

// ---- scores ------------------------------------------------------------------------

/** A score with two decimals, the en dash for a trial with none. */
export function scoreText(score: number | null | undefined): string {
  return typeof score === 'number' && Number.isFinite(score)
    ? new Intl.NumberFormat(activeFormat().locale, {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(score)
    : MISSING;
}

function scored(t: TrialRow): t is TrialRow & { score: number } {
  return t.status === 'ok' && typeof t.score === 'number' && Number.isFinite(t.score);
}

/** The best trial: the server's pick, else the highest score that ran. */
export function bestTrialIndex(data: TrialsData): number | null {
  if (data.best_index !== null && data.best_index !== undefined) return data.best_index;
  let best: (TrialRow & { score: number }) | null = null;
  for (const t of data.trials) if (scored(t) && (!best || t.score > best.score)) best = t;
  return best ? best.trial_index : null;
}

/** A score bar on a track from the lowest to the highest score (0 always in it), in percent. */
export interface ScoreBar {
  start: number;
  width: number;
  negative: boolean;
}

export function scoreBar(
  score: number | null | undefined,
  all: readonly number[],
): ScoreBar | null {
  if (typeof score !== 'number' || !Number.isFinite(score)) return null;
  const lo = Math.min(0, ...all);
  const hi = Math.max(0, ...all);
  if (hi === lo) return null;
  const zero = ((0 - lo) / (hi - lo)) * 100;
  const at = ((score - lo) / (hi - lo)) * 100;
  return { start: Math.min(zero, at), width: Math.abs(at - zero), negative: score < 0 };
}

export interface ScoreNoteText {
  tone: 'warn' | 'neutral';
  text: string;
}

/** The words of the note on the scores, or null when there is none. */
export function scoreNoteText(
  note: ScoreNote | null | undefined,
  trials: readonly TrialRow[],
  words: TrialWords = TRIAL_WORDS,
): ScoreNoteText | null {
  const ran = trials.filter(scored);
  switch (note) {
    case 'no_trades':
      return {
        tone: 'warn',
        text: t(
          'No trades in the train window, so {every} scored 0. The entry rules never fired on these tickers and dates. Try more tickers, a longer window, or looser entry settings.',
          { every: words.every },
        ),
      };
    case 'some_no_trades': {
      const none = ran.filter((t) => t.n_trades === 0).length;
      return {
        tone: 'neutral',
        text: t('{none} of {n} {many} made no trades and scored 0.', {
          none,
          n: ran.length,
          many: words.many,
        }),
      };
    }
    case 'all_zero':
      return {
        tone: 'neutral',
        text: t('{every} scored 0. That usually means no trades in the train window.', {
          every: capital(words.every),
        }),
      };
    case 'all_equal':
      return {
        tone: 'neutral',
        text: t('{every} scored {score}. The settings tried did not change the result.', {
          every: capital(words.every),
          score: scoreText(ran[0]?.score),
        }),
      };
    default:
      return null;
  }
}

// ---- order ------------------------------------------------------------------------------

export interface TrialSort {
  /** `trial`, `score`, `trades`, `outcome`, or a setting's name. */
  key: string;
  dir: 'asc' | 'desc';
}

function sortValue(t: TrialRow, key: string): number | string | null {
  switch (key) {
    case 'trial':
      return t.trial_index;
    case 'score':
      return scored(t) ? t.score : null;
    case 'trades':
      return t.n_trades ?? null;
    case 'outcome':
      return t.status === 'ok' ? 'Done' : 'Error';
    default: {
      const v = t.params[key];
      if (typeof v === 'number') return v;
      if (typeof v === 'boolean') return v ? 1 : 0;
      return v === null || v === undefined || v === '' ? null : String(v);
    }
  }
}

/**
 * The rows in `sort` order, missing values (a failed trial's score) last
 * either way, with the best trial pinned first.
 */
export function orderTrials<T extends TrialRow>(
  trials: readonly T[],
  sort: TrialSort,
  best: number | null,
): T[] {
  const factor = sort.dir === 'asc' ? 1 : -1;
  const rows = [...trials].sort((a, b) => {
    const x = sortValue(a, sort.key);
    const y = sortValue(b, sort.key);
    if (x === null || y === null) {
      if (x === y) return a.trial_index - b.trial_index;
      return x === null ? 1 : -1;
    }
    const c =
      typeof x === 'number' && typeof y === 'number'
        ? x - y
        : String(x).localeCompare(String(y), undefined, { numeric: true });
    return c === 0 ? a.trial_index - b.trial_index : factor * c;
  });
  if (best === null) return rows;
  const at = rows.findIndex((t) => t.trial_index === best);
  if (at > 0) rows.unshift(...rows.splice(at, 1));
  return rows;
}
