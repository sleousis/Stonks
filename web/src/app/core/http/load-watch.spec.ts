import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { toApiError } from './api-error';
import { LOAD_FAIL_MS, LoadRetryService } from './load-watch';

/** No read waits forever (REQ-UX-PAGE-6). */
describe('load watch', () => {
  let http: HttpClient;
  let controller: HttpTestingController;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpClient);
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    controller.verify();
    vi.useRealTimers();
  });

  it('turns a read with no answer in 60 s into an error that says so', () => {
    let failure: unknown = null;
    http.get('/api/portfolio').subscribe({ error: (e: unknown) => (failure = e) });
    const req = controller.expectOne('/api/portfolio');
    vi.advanceTimersByTime(LOAD_FAIL_MS - 1);
    expect(failure).toBeNull();
    vi.advanceTimersByTime(1);
    expect(req.cancelled).toBe(true);
    const err = toApiError(failure);
    expect(err.isNetwork).toBe(true);
    expect(err.message).toBe('Stonks did not answer in time. Try again.');
  });

  it('sends a waiting read again on Try again, and answers it once', () => {
    const answers: unknown[] = [];
    http.get('/api/portfolio').subscribe((v) => answers.push(v));
    const first = controller.expectOne('/api/portfolio');
    TestBed.inject(LoadRetryService).restart();
    expect(first.cancelled).toBe(true);
    controller.expectOne('/api/portfolio').flush({ ok: 1 });
    expect(answers).toEqual([{ ok: 1 }]);
  });

  it('never times out or resends a write', () => {
    let failure: unknown = null;
    http.post('/api/orders', {}).subscribe({ error: (e: unknown) => (failure = e) });
    const req = controller.expectOne('/api/orders');
    TestBed.inject(LoadRetryService).restart();
    vi.advanceTimersByTime(LOAD_FAIL_MS * 2);
    expect(req.cancelled).toBe(false);
    expect(failure).toBeNull();
    req.flush({});
  });

  it('leaves a read that answered alone', () => {
    const answers: unknown[] = [];
    http.get('/api/portfolio').subscribe((v) => answers.push(v));
    controller.expectOne('/api/portfolio').flush({ ok: 1 });
    TestBed.inject(LoadRetryService).restart();
    vi.advanceTimersByTime(LOAD_FAIL_MS * 2);
    controller.expectNone('/api/portfolio');
    expect(answers).toEqual([{ ok: 1 }]);
  });
});
