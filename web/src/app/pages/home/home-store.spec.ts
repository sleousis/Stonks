import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { HomeStore } from './home-store';

describe('HomeStore', () => {
  it('a section that asks late starts its own read and no other (REQ-UX-PAGE-8)', async () => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), HomeStore],
    });
    const http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;

    const store = TestBed.inject(HomeStore);
    store.need('guide');
    (await nextRequest(http, '/api/onboarding')).flush({ show: false, steps: [] });
    await tick();
    expect(store.guide.hasValue()).toBe(true);

    store.need('runs');
    (await nextRequest(http, '/api/ticks')).flush({ items: [], total: 0 });
    await tick();
    // Read again, the guide would go back to loading and its card would jump.
    http.expectNone((r) => r.url === '/api/onboarding');
    expect(store.guide.hasValue()).toBe(true);
  });
});
