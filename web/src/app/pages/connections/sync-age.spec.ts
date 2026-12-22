import { CSV_PROVIDER } from './connection-labels';
import { connection } from './connections.fixtures';
import { syncLate } from './sync-age';

describe('syncLate (REQ-UX-STATE-2)', () => {
  const now = Date.parse('2026-12-14T15:00:00Z');
  const at = (minutes: number) => new Date(now + minutes * 60_000).toISOString();
  const fresh = connection({
    last_sync_at: at(-10),
    last_sync_status: 'ok',
    next_sync_at: at(5),
  });

  it('is quiet while syncs run on time', () => {
    expect(syncLate(fresh, now)).toBeNull();
    expect(syncLate({ ...fresh, next_sync_at: at(-5) }, now)).toBeNull();
    expect(syncLate({ ...fresh, last_sync_at: null, next_sync_at: at(-90) }, now)).toBeNull();
  });

  it('says why once a sync is late or the last one failed', () => {
    expect(syncLate({ ...fresh, next_sync_at: at(-30) }, now)).toContain('late');
    expect(syncLate({ ...fresh, last_sync_status: 'error' }, now)).toContain('did not work');
  });

  it('never calls an imported file late', () => {
    expect(syncLate({ ...fresh, provider: CSV_PROVIDER, next_sync_at: at(-900) }, now)).toBeNull();
  });
});
