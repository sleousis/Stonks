import type { HaltView } from '../../api/models';
import { formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';

/**
 * Who started or ended a halt, in words: "You", the person's name, or
 * "Automatic" for a rule, a check or the server. Never an id (AO-17).
 */
export function actorText(
  actor: string | null | undefined,
  meId: string | null,
  names: ReadonlyMap<string, string> = new Map(),
): string {
  const raw = (actor ?? '').trim();
  const person = raw.startsWith('user:') || raw.startsWith('usr_');
  if (!person) return t('Automatic');
  const id = raw.replace(/^user:/, '');
  if (id === meId) return t('You');
  return names.get(id) ?? t('Another person');
}

/** "You, 10 Oct 15:39": who started a halt and when. */
export function startedText(h: HaltView, meId: string | null, names?: ReadonlyMap<string, string>) {
  return `${actorText(h.tripped_by, meId, names)}, ${formatDateTime(h.tripped_at)}`;
}

/** "Automatic, 20 Sep 10:00" or "Expired, ...": who ended a halt and when. */
export function endedText(h: HaltView, meId: string | null, names?: ReadonlyMap<string, string>) {
  const expired = !h.cleared_by || (h.cleared_by === 'system' && h.clear_reason === 'expired');
  const who = expired ? t('Expired') : actorText(h.cleared_by, meId, names);
  return h.cleared_at ? `${who}, ${formatDateTime(h.cleared_at)}` : who;
}
