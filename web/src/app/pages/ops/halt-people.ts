import type { HaltView } from '../../api/models';
import { formatDateTime } from '../../core/format/format';
import { actorText, haltSourceText } from '../../core/halts/halt-view';
import { t } from '../../core/i18n/translate';

/**
 * "Automatic, 20 Sep 10:00" or "Expired, ...": who ended a halt and when,
 * and where when it was not the console ("You, in Telegram, ...", REQ-UX-XAREA-3).
 */
export function endedText(h: HaltView, meId: string | null, names?: ReadonlyMap<string, string>) {
  const expired = !h.cleared_by || (h.cleared_by === 'system' && h.clear_reason === 'expired');
  const where = expired ? null : haltSourceText(h.cleared_source ?? null);
  const by = expired ? t('Expired') : actorText(h.cleared_by, meId, names);
  const who = where ? `${by}, ${where}` : by;
  return h.cleared_at ? `${who}, ${formatDateTime(h.cleared_at)}` : who;
}
