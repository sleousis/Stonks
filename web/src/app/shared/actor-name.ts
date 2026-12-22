import { t } from '../core/i18n/translate';

/**
 * Who did something, as people read it: "You", the person's name, or
 * "Stonks" for the system (F31). `service:cli` is someone at the shell. Never a raw id: a person without a name
 * reads "Another person".
 */
export function actorWords(
  actor: string | null | undefined,
  name: string | null | undefined,
  meId: string | null | undefined,
): string {
  const raw = (actor ?? '').trim();
  if (raw === 'service:cli') return t('An admin on the server');
  if (!raw || /^(service|system)(:|$)/i.test(raw)) return 'Stonks';
  if (/^user:/i.test(raw)) {
    if (meId && raw.slice('user:'.length) === meId) return t('You');
    return name?.trim() || t('Another person');
  }
  return name?.trim() || raw;
}
