import type { Text } from '../api/models';
import { activeLanguage } from '../core/i18n/language';
import { t } from '../core/i18n/translate';

/**
 * Each stop, gate or other step a strategy has switched off, said before it
 * goes on trial and before a person follows it (REQ-FLOW-WIRE-6). Null when
 * nothing is off.
 */
export function offText(names: readonly Text[] | null | undefined): string | null {
  if (!names?.length) return null;
  const greek = activeLanguage() === 'el';
  const said = names.map((n) => (greek && n.el) || n.en).join(', ');
  return names.length === 1
    ? t('This step is off, so it will not act: {names}.', { names: said })
    : t('These steps are off, so they will not act: {names}.', { names: said });
}
