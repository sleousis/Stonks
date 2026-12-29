import { t } from '../../core/i18n/translate';

/** "2 holdings have no price and are left out: ABC, XYZ.", or null with none. */
export function unpricedText(names: readonly string[]): string | null {
  if (!names.length) return null;
  const values = { n: names.length, names: names.join(', ') };
  return names.length === 1
    ? t('1 holding has no price and is left out: {names}.', values)
    : t('{n} holdings have no price and are left out: {names}.', values);
}

/** A read of a book's holdings, each valued in the book's `currency`. */
interface HoldingsRead {
  currency: string;
  unpriced?: readonly string[];
  /** Priced, but with no exchange rate to `currency`. */
  unconverted?: readonly string[];
  notes: readonly string[];
}

/** One sentence per reason a figure leaves holdings out (REQ-BOOKS-ST-2). */
export function leftOutTexts(v: HoldingsRead): string[] {
  const names = v.unconverted ?? [];
  const values = { n: names.length, names: names.join(', '), currency: v.currency };
  const unconverted = !names.length
    ? null
    : names.length === 1
      ? t('1 holding has no exchange rate to {currency} and is left out: {names}.', values)
      : t('{n} holdings have no exchange rate to {currency} and are left out: {names}.', values);
  return [unpricedText(v.unpriced ?? []), unconverted].filter((text) => text !== null);
}

/** The API's notes, less the one {@link leftOutTexts} already says by name. */
export function otherNotes(v: HoldingsRead): string[] {
  return v.notes.filter((n) => !v.unconverted?.length || !n.includes(' holdings are left out of '));
}
