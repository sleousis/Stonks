import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';

import { provideApi } from '../../api/provide-api';
import { tick } from '../../../testing/http';
import { AuthTokenService } from '../auth/auth-token.service';
import type { FetchLike } from '../jobs/jobs.service';
import { ConnectivityService } from '../pwa/connectivity.service';
import { FIRST_SCREEN_FETCH, FirstScreenService } from './first-screen';

/** A stream the test writes events into. */
function stream() {
  const encoder = new TextEncoder();
  const queue: string[] = [];
  let wake: (() => void) | null = null;
  let closed = false;
  return {
    body: {
      getReader: () =>
        ({
          read: async () => {
            while (!queue.length && !closed) await new Promise<void>((r) => (wake = r));
            const next = queue.shift();
            return next === undefined
              ? { done: true, value: undefined }
              : { done: false, value: encoder.encode(next) };
          },
        }) as unknown as ReadableStreamDefaultReader<Uint8Array>,
    },
    push(name: string, data: object) {
      queue.push(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
      wake?.();
    },
    close() {
      closed = true;
      wake?.();
    },
  };
}

describe('FirstScreenService (REQ-API-MOB-1)', () => {
  let fetchFn: ReturnType<typeof vi.fn<FetchLike>>;
  let sse: ReturnType<typeof stream>;
  let controller: HttpTestingController;
  let http: HttpClient;
  let screen: FirstScreenService;

  function setUp(token: string | null = 'tok') {
    sse = stream();
    fetchFn = vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: sse.body }));
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: FIRST_SCREEN_FETCH, useValue: fetchFn },
      ],
    });
    TestBed.inject(AuthTokenService).setToken(token);
    controller = TestBed.inject(HttpTestingController);
    http = TestBed.inject(HttpClient);
    screen = TestBed.inject(FirstScreenService);
  }

  const get = (url: string) => firstValueFrom(http.get(url));

  beforeEach(() => {
    globalThis.history.replaceState(null, '', '/');
    localStorage.clear();
  });
  afterEach(() => {
    screen.forget();
    sse.close();
    sessionStorage.clear();
    localStorage.clear();
    controller.verify();
  });

  it('answers a read from the stream, whatever order its parameters come in', async () => {
    setUp();
    screen.start();
    const asked = get('/api/orders?portfolio_id=pf_1&limit=50');
    sse.push('start', {
      paths: ['/api/orders?limit=50&portfolio_id=pf_1'],
      versions: { halts: 'a' },
    });
    sse.push('read', { path: '/api/orders?limit=50&portfolio_id=pf_1', body: { items: [1] } });
    expect(await asked).toEqual({ items: [1] });
    expect(screen.versions()).toEqual({ halts: 'a' });
    expect(fetchFn.mock.calls[0][1]?.headers).toMatchObject({ Authorization: 'Bearer tok' });
  });

  it('gives two readers of one path their own copy', async () => {
    setUp();
    screen.start();
    sse.push('start', { paths: ['/api/subscriptions'] });
    sse.push('read', { path: '/api/subscriptions', body: { items: [] } });
    const [a, b] = await Promise.all([get('/api/subscriptions'), get('/api/subscriptions')]);
    expect(a).toEqual(b);
    expect(a).not.toBe(b);
  });

  it('asks the route itself for a skipped or unlisted read', async () => {
    setUp();
    screen.start();
    sse.push('start', { paths: ['/api/pnl'] });
    sse.push('skip', { path: '/api/pnl' });
    const skipped = get('/api/pnl');
    const unlisted = get('/api/health');
    await tick();
    controller.expectOne('/api/pnl').flush({ rows: [] });
    controller.expectOne('/api/health').flush({ status: 'ok' });
    expect(await skipped).toEqual({ rows: [] });
    expect(await unlisted).toEqual({ status: 'ok' });
  });

  it('lets every read go on its own when the stream fails', async () => {
    setUp();
    fetchFn.mockResolvedValue({ ok: false, status: 401, body: null });
    screen.start();
    const asked = get('/api/auth/me');
    await tick();
    controller.expectOne('/api/auth/me').flush({ role: 'trader' });
    expect(await asked).toEqual({ role: 'trader' });
  });

  it('lets the open reads go on their own when the stream ends early', async () => {
    setUp();
    screen.start();
    sse.push('start', { paths: ['/api/pnl'] });
    const asked = get('/api/pnl');
    await tick();
    sse.close();
    await tick();
    controller.expectOne('/api/pnl').flush({ rows: [1] });
    expect(await asked).toEqual({ rows: [1] });
  });

  it('drops what is left once the person changes anything', async () => {
    setUp();
    screen.start();
    sse.push('start', { paths: ['/api/subscriptions'] });
    sse.push('read', { path: '/api/subscriptions', body: { items: [] } });
    expect(await get('/api/subscriptions')).toEqual({ items: [] });
    const write = firstValueFrom(http.post('/api/subscriptions', {}));
    controller.expectOne('/api/subscriptions').flush({ id: 'sub_1' });
    await write;
    const again = get('/api/subscriptions');
    controller.expectOne('/api/subscriptions').flush({ items: ['sub_1'] });
    expect(await again).toEqual({ items: ['sub_1'] });
  });

  it('counts what the stream sends as an answer from Stonks, and a kept answer as none (REQ-QUAL-RES-12)', async () => {
    setUp();
    const answered = vi.spyOn(TestBed.inject(ConnectivityService), 'answered');
    screen.start();
    sse.push('start', { paths: ['/api/subscriptions'] });
    sse.push('read', { path: '/api/subscriptions', body: { items: [] } });
    await tick();
    expect(answered).toHaveBeenCalled();

    // Stonks went away since: the copy still serves, but it proves nothing.
    answered.mockClear();
    expect(await get('/api/subscriptions')).toEqual({ items: [] });
    expect(answered).not.toHaveBeenCalled();
  });

  it('asks for the picked portfolio when this browser holds one pick', async () => {
    setUp();
    localStorage.setItem('stonks.portfolio.usr_1', 'pf 2');
    screen.start();
    expect(fetchFn.mock.calls[0][0]).toBe('/api/console/first-screen?portfolio_id=pf%202');
  });

  it('guesses no portfolio when two people picked on this browser', () => {
    setUp();
    localStorage.setItem('stonks.portfolio.usr_1', 'pf_1');
    localStorage.setItem('stonks.portfolio.usr_2', 'pf_2');
    screen.start();
    expect(fetchFn.mock.calls[0][0]).toBe('/api/console/first-screen');
  });

  it('opens no stream on another page or for someone signed out', () => {
    document.cookie = 'stonks_csrf=; Max-Age=0; path=/';
    setUp(null);
    screen.start();
    TestBed.inject(AuthTokenService).setToken('tok');
    globalThis.history.replaceState(null, '', '/orders');
    screen.start();
    expect(fetchFn).not.toHaveBeenCalled();
  });
});
