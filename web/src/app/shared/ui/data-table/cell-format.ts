// One formatter per cell format, so a figure reads the same in every table.
// Pure functions: the data table and the row detail both call them.

import {
  MISSING,
  columnDigits,
  formatAgoFull,
  formatDate,
  formatDateTime,
  formatMoney,
  formatMs,
  formatNumber,
  formatPercent,
  formatQuantity,
  formatRatio,
  formatTime,
  humanizeTag,
  toneClass,
} from '../../../core/format/format';
import { t } from '../../../core/i18n/translate';
import { PILL_WORDS, type PillTone } from '../status-pill';
import type { CellFormat, CellValue, TableColumn } from './table-types';

export interface CellText {
  /** What the eye reads. */
  text: string;
  /** What a screen reader hears instead, when it differs. */
  aria?: string;
  /** Hover text: the full value behind a short one. */
  title?: string;
  /** Gain or loss colour; the sign is always in the text too (REQ-UX-DS-8). */
  tone?: 'gain' | 'loss' | '';
  /** ISO instant for `<time datetime>` (ago cells). */
  datetime?: string;
  /** Tags format: one word per tag. */
  tags?: readonly string[];
  /** Status format: the pill's tone and the raw key for its form. */
  pill?: { tone: PillTone | null; status: string };
}

export interface CellContext {
  /** The column's one precision (`columnDigitsFor`). */
  digits?: number | null;
  /** The column's shared currency, shown in the header, so cells drop it. */
  headerCurrency?: string | null;
  /** For time ago; tests pass a fixed clock. */
  now?: Date;
}

const NUMERIC: ReadonlySet<CellFormat> = new Set([
  'number',
  'integer',
  'money',
  'signedMoney',
  'price',
  'quantity',
  'percent',
  'signedPercent',
  'ratio',
  'score',
]);

// Bare figures and stamps: Martian Mono. Words next to figures ("1h ago",
// "Under 1 s") stay in the text face with tabular figures (`.num-text`).
const FIGURES: ReadonlySet<CellFormat> = new Set([...NUMERIC, 'date', 'datetime', 'time']);
const TEXT_FIGURES: ReadonlySet<CellFormat> = new Set(['ago', 'duration']);

/** Right-aligned, sorts high to low first. */
export function isNumericFormat(format: CellFormat | undefined): boolean {
  return !!format && NUMERIC.has(format);
}

/** Set in the mono figure face. */
export function isFigureFormat(format: CellFormat | undefined): boolean {
  return !!format && FIGURES.has(format);
}

/** Words with figures: the text face with tabular figures. */
export function isTextFigureFormat(format: CellFormat | undefined): boolean {
  return !!format && TEXT_FIGURES.has(format);
}

/**
 * A word in a figure column ("Not listed yet", "3% in 5 days"): set in the
 * text face, not mono. Upper-case unit labels (US$, CHF) are not words.
 */
export function isWordText(text: string | null | undefined): boolean {
  return !!text && /[a-z]{2,}/.test(text);
}

export function isMissing(value: unknown): boolean {
  return value === null || value === undefined || value === '';
}

/** The value a column sorts, filters and compares on. */
export function rawValue<T>(row: T, col: TableColumn<T>): CellValue {
  if (col.value) return col.value(row);
  return (row as Record<string, CellValue>)[col.key];
}

/**
 * One precision for a number or percent column over all its rows: the
 * fewest decimals that keep the distinct values distinct. Whole numbers
 * show none; other numbers 2 to 4; percents 2. Null for other formats.
 */
export function columnDigitsFor<T>(rows: readonly T[], col: TableColumn<T>): number | null {
  if (col.digits !== undefined) return col.digits;
  const nums = rows
    .map((r) => rawValue(r, col))
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  switch (col.format) {
    case 'number':
      if (nums.every((v) => Number.isInteger(v))) return 0;
      return columnDigits(nums, 2, 4);
    case 'percent':
    case 'signedPercent':
      // The app reads every percent to 2 places; a column says otherwise
      // with `digits`.
      return 2;
    default:
      return null;
  }
}

/**
 * The currency every row of a money column shares, or null when they differ
 * or a row's currency is unknown: the header then claims nothing.
 */
export function headerCurrency<T>(rows: readonly T[], col: TableColumn<T>): string | null {
  if (col.format !== 'money' && col.format !== 'signedMoney' && col.format !== 'price') return null;
  if (!rows.length) return null;
  const seen = new Set<string>();
  for (const r of rows) {
    if (isMissing(rawValue(r, col))) continue;
    const code = col.currency(r);
    if (!code) return null;
    seen.add(code === 'GBp' ? 'GBX' : code.toUpperCase());
  }
  return seen.size === 1 ? [...seen][0] : null;
}

const CURRENCY_SHORT: Readonly<Record<string, string>> = {
  USD: 'US$',
  EUR: '€',
  GBP: '£',
  JPY: '¥',
  CHF: 'CHF',
};

/** The currency as a header label: "US$", "€", or the code. */
export function currencyLabel(code: string): string {
  return CURRENCY_SHORT[code] ?? code;
}

/** Format one cell. Missing values are the one en dash. */
export function formatCell<T>(
  value: CellValue,
  col: TableColumn<T>,
  row: T,
  ctx: CellContext = {},
): CellText {
  const duration = col.format === 'duration' && col.duration ? col.duration(row) : undefined;
  if (duration === undefined ? isMissing(value) : isMissing(duration)) return { text: MISSING };
  const tone = col.tone && typeof value === 'number' ? toneClass(value) : '';
  if (col.display && col.format !== 'status' && col.format !== 'tags') {
    return { text: col.display(row), tone };
  }
  const digits = col.digits ?? ctx.digits ?? undefined;
  const num = value as number;
  switch (col.format) {
    case 'number':
      return { text: formatNumber(num, { digits, fixed: digits !== undefined }), tone };
    case 'integer':
      return { text: formatNumber(num, { digits: 0 }), tone };
    case 'ratio':
      return { text: formatRatio(num), tone };
    case 'score':
      return { text: formatNumber(num, { digits: digits ?? 2, fixed: true }), tone };
    case 'money':
    case 'signedMoney':
    case 'price':
      return {
        text: formatMoney(num, {
          signed: col.format === 'signedMoney' || col.tone,
          digits,
          price: col.format === 'price',
          currency: col.currency(row),
          bare: !!ctx.headerCurrency,
        }),
        tone,
      };
    case 'quantity':
      return { text: formatQuantity(num), tone };
    case 'percent':
    case 'signedPercent':
      return {
        text: formatPercent(num, {
          digits: digits ?? 2,
          signed: col.format === 'signedPercent' || col.tone,
        }),
        tone,
      };
    case 'date':
      return { text: formatDate(String(value)) };
    case 'datetime':
      return { text: formatDateTime(String(value)) };
    case 'time':
      return { text: formatTime(String(value)), title: formatDateTime(String(value)) };
    case 'ago': {
      const ago = formatAgoFull(String(value), ctx.now);
      return { text: ago.text, title: ago.full, aria: ago.label, datetime: ago.datetime };
    }
    case 'duration':
      return { text: formatMs(duration ?? num) };
    case 'onOff':
      return { text: value ? t('On') : t('Off') };
    case 'yesNo':
      return { text: value ? t('Yes') : t('No') };
    case 'tags': {
      const tags = (col.tags ? col.tags(row) : String(value).split(','))
        .map((t) => humanizeTag(t))
        .filter(Boolean);
      if (!tags.length) return { text: MISSING };
      return { text: tags.join(', '), tags };
    }
    case 'status': {
      const raw = String(value);
      const mapped = col.status?.(row);
      const word = mapped?.word ?? PILL_WORDS[raw.toLowerCase()] ?? humanizeTag(raw);
      return { text: word, pill: { tone: mapped?.tone ?? null, status: mapped?.status ?? raw } };
    }
    default:
      return {
        text: typeof value === 'boolean' ? (value ? t('Yes') : t('No')) : String(value),
        tone,
      };
  }
}
