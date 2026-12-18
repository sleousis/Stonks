import { connection } from './connections.fixtures';
import { SYNC_STATE_LABEL, SYNC_STATE_STATUS, syncOf } from './sync-age';

describe('sync state words (REQ-EXEC-CONN-12)', () => {
  it('names every state apart', () => {
    const labels = Object.values(SYNC_STATE_LABEL);
    expect(new Set(labels).size).toBe(5);
    expect(Object.keys(SYNC_STATE_STATUS)).toEqual(Object.keys(SYNC_STATE_LABEL));
  });

  it('hands the server verdict on to the shared note', () => {
    const c = connection({ sync_state: 'error', last_error: 'busy', next_sync_at: '2026-09-27' });
    expect(syncOf(c)).toMatchObject({ connection_id: c.id, state: 'error', reason: 'busy' });
  });
});
