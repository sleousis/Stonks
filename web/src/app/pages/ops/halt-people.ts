import type { HaltView } from '../../api/models';
import { formatDateTime } from '../../core/format/format';
import { actorText } from '../../core/halts/halt-view';
import { t } from '../../core/i18n/translate';

/** "Automatic, 20 Sep 10:00" or "Expired, ...": who ended a halt and when. */
export function endedText(h: HaltView, meId: string | null, names?: ReadonlyMap<string, string>) {
  const expired = !h.cleared_by || (h.cleared_by === 'system' && h.clear_reason === 'expired');
  const who = expired ? t('Expired') : actorText(h.cleared_by, meId, names);
  return h.cleared_at ? `${who}, ${formatDateTime(h.cleared_at)}` : who;
}
