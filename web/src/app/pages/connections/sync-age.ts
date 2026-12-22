import type { ConnectionView } from '../../api/models';
import { t } from '../../core/i18n/translate';
import { CSV_PROVIDER } from './connection-labels';

/** A sync this long past its planned time is late, not just next in line. */
const LATE_AFTER_MS = 15 * 60_000;

/**
 * Why a broker's figures are older than its sync interval, in one sentence,
 * or null while they are fresh (REQ-UX-STATE-2). Imported files have no
 * interval, and a first sync has no figures yet.
 */
export function syncLate(
  c: Pick<
    ConnectionView,
    'provider' | 'status' | 'last_sync_at' | 'last_sync_status' | 'next_sync_at'
  >,
  now = Date.now(),
): string | null {
  if (c.provider === CSV_PROVIDER || !c.last_sync_at) return null;
  if (c.last_sync_status === 'error') {
    return t('The last sync did not work, so the figures are from an earlier one.');
  }
  const due = c.next_sync_at ? Date.parse(c.next_sync_at) : NaN;
  if (Number.isFinite(due) && now - due > LATE_AFTER_MS) {
    return t('The next sync is late, so the figures may have moved since.');
  }
  return null;
}
