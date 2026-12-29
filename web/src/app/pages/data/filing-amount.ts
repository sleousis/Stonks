import type { ReviewFigure } from '../../api/models';

/** What one printed unit stands for in a filing ("in millions"). */
export const SCALES = [1, 1_000, 1_000_000] as const;
export type Scale = (typeof SCALES)[number];

/**
 * An amount typed as a US filing prints it: `1,234.5`, `$56`, or `(78)` for a
 * negative. `null` for anything else, so a typing slip is never guessed at.
 */
export function readAmount(text: string): number | null {
  const plain = text.replace(/[\s$]/g, '');
  const loss = /^\((.+)\)$/.exec(plain);
  const digits = (loss ? loss[1] : plain).replace(/^[-−]/, '');
  const negative = !!loss || /^[-−]/.test(plain);
  if (!/^(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$|^\.\d+$/.test(digits)) return null;
  const value = Number(digits.replace(/,/g, ''));
  return negative && value !== 0 ? -value : value;
}

/** Per share figures are printed in full, whatever the rest is printed in. */
export function perShare(figure: ReviewFigure): boolean {
  return /\/shares$/i.test(figure.unit);
}

/** The full amount behind what was typed, in the scale the filing prints in. */
export function fullAmount(typed: number, figure: ReviewFigure, scale: Scale): number {
  return perShare(figure) ? typed : typed * scale;
}
