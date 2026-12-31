import { t } from '../core/i18n/translate';
import { humanize } from './humanize';

/** The data providers by the name a trader knows. */
export const SOURCE_LABELS: Readonly<Record<string, string>> = {
  eodhd: 'EODHD',
  yahoo: 'Yahoo Finance',
  defillama: 'DefiLlama',
};

/** "EODHD" for `eodhd`; an unknown provider is humanized. */
export function sourceLabel(id: string | null | undefined): string {
  if (!id) return '';
  // The canned source of a demo install: never "Fake".
  if (id === 'fake') return t('Demo data');
  return SOURCE_LABELS[id] ?? humanize(id);
}
