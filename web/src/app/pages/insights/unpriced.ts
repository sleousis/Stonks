import { t } from '../../core/i18n/translate';

/** "2 holdings have no price and are left out: ABC, XYZ.", or null with none. */
export function unpricedText(names: readonly string[]): string | null {
  if (!names.length) return null;
  const values = { n: names.length, names: names.join(', ') };
  return names.length === 1
    ? t('1 holding has no price and is left out: {names}.', values)
    : t('{n} holdings have no price and are left out: {names}.', values);
}
