import { HttpClient, HttpHeaders } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { ToastService } from '../notify/toast.service';
import { IDEMPOTENCY_HEADER, SILENT_HEADERS } from './interceptors';
import { RETRIES } from './retry';

const URL = '/api/portfolios';

function problem(status: number, code?: string) {
  return { type: 'about:blank', title: 'Unavailable', status, detail: 'No.', code };
}

/** The shared retry rule of the console client (REQ-API-MOB-4). */
describe('retries', () => {
  let http: HttpClient;
  let controller: HttpTestingController;
  let toasts: ToastService;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpClient);
    controller = TestBed.inject(HttpTestingController);
    toasts = TestBed.inject(ToastService);
  });

  afterEach(() => {
    controller.verify();
    vi.useRealTimers();
  });

  function drop(url = URL): void {
    controller.expectOne(url).error(new ProgressEvent('error'), { status: 0 });
  }

  it('asks a failed read again with growing waits and gets the answer', () => {
    const answers: unknown[] = [];
    http.get(URL).subscribe((v) => answers.push(v));
    drop();
    vi.advanceTimersByTime(499);
    controller.expectNone(URL);
    vi.advanceTimersByTime(1);
    drop();
    vi.advanceTimersByTime(999);
    controller.expectNone(URL);
    vi.advanceTimersByTime(1);
    controller.expectOne(URL).flush(problem(502), { status: 502, statusText: 'Bad Gateway' });
    vi.advanceTimersByTime(2000);
    controller.expectOne(URL).flush([1]);
    expect(answers).toEqual([[1]]);
  });

  it('gives up after three retries and only then reports the failure', () => {
    let failed: unknown = null;
    http.get(URL).subscribe({ error: (e: unknown) => (failed = e) });
    for (let n = 0; n < RETRIES; n++) {
      controller.expectOne(URL).flush(problem(503, 'lake_busy'), {
        status: 503,
        statusText: 'Busy',
        headers: { 'Retry-After': '2' },
      });
      expect(failed).toBeNull();
      vi.advanceTimersByTime(5000);
    }
    controller.expectOne(URL).flush(problem(504), { status: 504, statusText: 'Gateway Timeout' });
    expect(failed).not.toBeNull();
    vi.advanceTimersByTime(60_000);
    controller.expectNone(URL);
  });

  it("waits the server's Retry-After, at most 5 s", () => {
    http.get(URL).subscribe();
    controller.expectOne(URL).flush(problem(503, 'starting'), {
      status: 503,
      statusText: 'Starting',
      headers: { 'Retry-After': '60' },
    });
    vi.advanceTimersByTime(4999);
    controller.expectNone(URL);
    vi.advanceTimersByTime(1);
    controller.expectOne(URL).flush([]);
  });

  it('never asks again for a refusal, a bug, a 503 with no time to come back or a background poll', () => {
    http.get(URL).subscribe({ error: () => undefined });
    controller.expectOne(URL).flush(problem(503), { status: 503, statusText: 'Unavailable' });
    http.get(URL).subscribe({ error: () => undefined });
    controller.expectOne(URL).flush(problem(404), { status: 404, statusText: 'Not Found' });
    http.get(URL).subscribe({ error: () => undefined });
    controller.expectOne(URL).flush(problem(500), { status: 500, statusText: 'Error' });
    http.get(URL, { headers: new HttpHeaders(SILENT_HEADERS) }).subscribe({
      error: () => undefined,
    });
    drop();
    vi.advanceTimersByTime(60_000);
    controller.expectNone(URL);
  });

  it('never sends a write without an idempotency key again', () => {
    http.put(URL, {}).subscribe({ error: () => undefined });
    controller.expectOne(URL).flush(problem(503, 'lake_busy'), {
      status: 503,
      statusText: 'Busy',
      headers: { 'Retry-After': '1' },
    });
    vi.advanceTimersByTime(60_000);
    controller.expectNone(URL);
  });

  it('sends a keyed write again, with the same key, while the server was still starting', () => {
    const answers: unknown[] = [];
    http.post(URL, { name: 'x' }).subscribe((v) => answers.push(v));
    const first = controller.expectOne(URL);
    const key = first.request.headers.get(IDEMPOTENCY_HEADER);
    expect(key).toBeTruthy();
    first.flush(problem(503, 'starting'), {
      status: 503,
      statusText: 'Starting',
      headers: { 'Retry-After': '1' },
    });
    vi.advanceTimersByTime(1000);
    const again = controller.expectOne(URL);
    expect(again.request.headers.get(IDEMPOTENCY_HEADER)).toBe(key);
    again.flush(problem(409, 'idempotency_key_in_flight'), {
      status: 409,
      statusText: 'Conflict',
      headers: { 'Retry-After': '1' },
    });
    vi.advanceTimersByTime(1000);
    controller.expectOne(URL).flush({ id: 'p1' });
    expect(answers).toEqual([{ id: 'p1' }]);
    expect(toasts.toasts()).toEqual([]);
  });

  it('never sends a keyed write again when a busy store may have cut it short', () => {
    // An order can be at the broker when the lock hits, so only the person repeats it.
    for (const code of ['state_busy', 'lake_busy']) {
      let failed: unknown = null;
      http.post('/api/orders', {}).subscribe({ error: (e: unknown) => (failed = e) });
      controller.expectOne('/api/orders').flush(problem(503, code), {
        status: 503,
        statusText: 'Busy',
        headers: { 'Retry-After': '1' },
      });
      expect(failed).not.toBeNull();
      vi.advanceTimersByTime(60_000);
      controller.expectNone('/api/orders');
    }
  });

  it('never sends a keyed write again after a timeout or a lost connection', () => {
    http.post(URL, {}).subscribe({ error: () => undefined });
    controller.expectOne(URL).flush(problem(503, 'timeout'), {
      status: 503,
      statusText: 'Timeout',
      headers: { 'Retry-After': '5' },
    });
    http.post(URL, {}).subscribe({ error: () => undefined });
    drop();
    // The lost write is looked up by its key, never sent again (REQ-UX-RESIL-9).
    controller
      .expectOne((r) => r.url.startsWith('/api/requests/'))
      .flush({ state: 'unknown', status: null, body: null });
    vi.advanceTimersByTime(60_000);
    controller.expectNone(URL);
  });
});
