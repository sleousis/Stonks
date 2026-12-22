import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { provideApi } from '../../api/provide-api';
import { ToastService } from '../notify/toast.service';
import { toApiError } from './api-error';

/** A write that lost its connection is read back, never sent again (REQ-UX-RESIL-9). */
describe('write outcome', () => {
  let http: HttpClient;
  let controller: HttpTestingController;
  let toasts: ToastService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpClient);
    controller = TestBed.inject(HttpTestingController);
    toasts = TestBed.inject(ToastService);
  });

  afterEach(() => controller.verify());

  function dropConnection(url: string, method = 'POST') {
    const req = controller.expectOne((r) => r.url === url && r.method === method);
    req.error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' });
    return req;
  }

  async function failure(promise: Promise<unknown>) {
    try {
      await promise;
    } catch (err) {
      return toApiError(err);
    }
    throw new Error('expected a failure');
  }

  it('never sends a failed write again and asks Stonks what became of it', async () => {
    const done = firstValueFrom(http.post('/api/halts/kill', { scope: 'user' }));
    const sent = dropConnection('/api/halts/kill');
    const key = sent.request.headers.get('Idempotency-Key')!;
    expect(key).toBeTruthy();

    const lookup = controller.expectOne(`/api/requests/${key}`);
    expect(lookup.request.method).toBe('GET');
    lookup.flush({ state: 'unknown', status: null, body: null });

    const err = await failure(done);
    expect(err.code).toBe('write_not_received');
    expect(err.message).toContain('did not reach Stonks, so nothing was changed');
    // The write itself was sent once.
    controller.expectNone((r) => r.url === '/api/halts/kill');
    expect(toasts.toasts().at(-1)?.message).toContain('did not reach Stonks');
  });

  it('shows the result when Stonks got the write before the connection dropped', async () => {
    const done = firstValueFrom(http.post('/api/halts/kill', { scope: 'user' }));
    const key = dropConnection('/api/halts/kill').request.headers.get('Idempotency-Key')!;
    controller
      .expectOne(`/api/requests/${key}`)
      .flush({ state: 'done', status: 201, body: { id: 'h1', kind: 'kill_switch' } });
    expect(await done).toEqual({ id: 'h1', kind: 'kill_switch' });
    expect(toasts.toasts()).toHaveLength(0);
  });

  it('passes on a refusal Stonks kept', async () => {
    const done = firstValueFrom(http.post('/api/orders', {}));
    const key = dropConnection('/api/orders').request.headers.get('Idempotency-Key')!;
    controller.expectOne(`/api/requests/${key}`).flush({
      state: 'done',
      status: 409,
      body: { title: 'Conflict', status: 409, detail: 'trading is stopped' },
    });
    const err = await failure(done);
    expect(err.status).toBe(409);
    expect(err.message).toBe(
      'Trading is stopped. Reload the page to see where it stands, then try again.',
    );
  });

  it('says Stonks is still working on a write that still runs', async () => {
    const done = firstValueFrom(http.post('/api/orders', {}));
    const key = dropConnection('/api/orders').request.headers.get('Idempotency-Key')!;
    controller
      .expectOne(`/api/requests/${key}`)
      .flush({ state: 'running', status: null, body: null });
    expect((await failure(done)).code).toBe('write_running');
  });

  it('says it is not known when Stonks cannot be asked either', async () => {
    const done = firstValueFrom(http.post('/api/orders', {}));
    const key = dropConnection('/api/orders').request.headers.get('Idempotency-Key')!;
    controller
      .expectOne(`/api/requests/${key}`)
      .error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' });
    const err = await failure(done);
    expect(err.code).toBe('write_unknown');
    expect(err.message).toContain('not known whether this went through');
  });

  it('says it is not known for a write with no key to look up', async () => {
    const done = firstValueFrom(http.delete('/api/orders/o1'));
    dropConnection('/api/orders/o1', 'DELETE');
    controller.expectNone((r) => r.url.startsWith('/api/requests/'));
    expect((await failure(done)).code).toBe('write_unknown');
  });

  it('treats a proxy 502 on a write as a lost connection too', async () => {
    const done = firstValueFrom(http.post('/api/orders', {}));
    const sent = controller.expectOne('/api/orders');
    sent.flush('<html>502 Bad Gateway</html>', { status: 502, statusText: 'Bad Gateway' });
    const key = sent.request.headers.get('Idempotency-Key')!;
    controller
      .expectOne(`/api/requests/${key}`)
      .flush({ state: 'unknown', status: null, body: null });
    expect((await failure(done)).code).toBe('write_not_received');
  });

  it('leaves sign-in alone: no lookup, the plain unreachable sentence', async () => {
    const done = firstValueFrom(http.post('/api/auth/login', { email: 'a', password: 'b' }));
    dropConnection('/api/auth/login');
    controller.expectNone((r) => r.url.startsWith('/api/requests/'));
    const err = await failure(done);
    expect(err.message).toBe(
      "Can't reach Stonks. Check your connection or Tailscale, then try again.",
    );
  });

  it('passes on errors that are answers from Stonks', async () => {
    const done = firstValueFrom(http.post('/api/orders', {}));
    controller
      .expectOne('/api/orders')
      .flush(
        { title: 'Conflict', status: 409, detail: 'no' },
        { status: 409, statusText: 'Conflict' },
      );
    controller.expectNone((r) => r.url.startsWith('/api/requests/'));
    const err = await failure(done);
    expect(err.status).toBe(409);
  });
});
