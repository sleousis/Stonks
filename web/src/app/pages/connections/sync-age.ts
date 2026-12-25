import type { BrokerSyncView, ConnectionView } from '../../api/models';
import { msg } from '../../core/i18n/translate';

type SyncState = ConnectionView['sync_state'];

/** How fresh a connection's figures are, in the words of REQ-EXEC-CONN-12. */
export const SYNC_STATE_LABEL: Record<SyncState, string> = {
  never_synced: msg('Never synced'),
  syncing: msg('Syncing now'),
  synced: msg('Synced'),
  stale: msg('Out of date'),
  error: msg('Sync failed'),
};

/** The status pill's tone for each state. */
export const SYNC_STATE_STATUS: Record<SyncState, string> = {
  never_synced: 'queued',
  syncing: 'running',
  synced: 'ok',
  stale: 'warn',
  error: 'error',
};

/** A connection in the shape the portfolios carry, for `app-broker-sync-note`. */
export function syncOf(c: ConnectionView): BrokerSyncView {
  return {
    connection_id: c.id,
    provider: c.provider,
    state: c.sync_state,
    last_sync_at: c.last_sync_at,
    reason: c.last_error,
    next_sync_at: c.next_sync_at,
  };
}
