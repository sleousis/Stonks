import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { BrokerSyncView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { sessionStub } from '../../pages/connections/connections.fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { BrokerSyncNote, syncNoteWords } from './broker-sync-note';

function sync(over: Partial<BrokerSyncView> = {}): BrokerSyncView {
  return {
    connection_id: 'con_1',
    provider: 'alpaca',
    state: 'synced',
    last_sync_at: '2026-09-25T14:00:00Z',
    reason: null,
    next_sync_at: null,
    ...over,
  };
}

describe('BrokerSyncNote (REQ-EXEC-CONN-12)', () => {
  it('is quiet unless the figures are old', () => {
    for (const state of ['synced', 'syncing', 'never_synced'] as const) {
      expect(syncNoteWords(sync({ state }))).toBeNull();
    }
  });

  it('gives the reason and the next try', () => {
    expect(syncNoteWords(sync({ state: 'stale' }))?.why).toContain('overdue');
    const failed = syncNoteWords(
      sync({ state: 'error', reason: 'the broker is busy', next_sync_at: '2026-09-25T15:00:00Z' }),
    );
    expect(failed?.why).toBe('The last sync did not work: the broker is busy.');
    expect(failed?.next).toContain('tries again at');
    expect(syncNoteWords(sync({ state: 'error' }))?.next).toContain(
      'does not try again on its own',
    );
  });

  function render(view: BrokerSyncView, allowed = true) {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: SessionService, useValue: sessionStub(allowed) },
      ],
    });
    const fixture = TestBed.createComponent(BrokerSyncNote);
    fixture.componentRef.setInput('sync', view);
    fixture.detectChanges();
    return fixture;
  }

  it('syncs again from the button and tells the page', async () => {
    const fixture = render(sync({ state: 'error', reason: 'busy' }));
    const http = TestBed.inject(HttpTestingController);
    const done = vi.fn();
    fixture.componentInstance.synced.subscribe(done);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-as-of')?.textContent).toContain('As of');
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/connections/con_1');
    el.querySelector('button')!.click();
    (await nextRequest(http, '/api/connections/con_1/sync', 'POST')).flush({ status: 'ok' });
    await tick();
    expect(done).toHaveBeenCalledTimes(1);
    http.verify();
  });

  it('offers no button to a person who may not sync', () => {
    expect(
      render(sync({ state: 'stale' }), false).nativeElement.querySelector('button'),
    ).toBeNull();
  });
});
