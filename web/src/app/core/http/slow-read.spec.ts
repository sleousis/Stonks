import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { ToastService } from '../notify/toast.service';
import { AGE_HEADER, BUSY_RETRIES } from './slow-read';

const URL = '/api/market/coverage';
const BUSY = {
  type: 'about:blank',
  title: 'Busy',
  status: 503,
  code: 'still_reading',
  detail: 'Busy.',
};

/** Slow reads: asked again while busy, and old figures say so (REQ-QUAL-RES-2). */
describe('slow reads', () => {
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

  function busy(body: object = BUSY): void {
    controller
      .expectOne(URL)
      .flush(body, { status: 503, statusText: 'Busy', headers: { 'Retry-After': '5' } });
  }

  it('asks a busy read again after Retry-After', () => {
    const answers: unknown[] = [];
    http.get(URL).subscribe((v) => answers.push(v));
    busy();
    vi.advanceTimersByTime(4999);
    controller.expectNone(URL);
    vi.advanceTimersByTime(1);
    controller.expectOne(URL).flush([1]);
    expect(answers).toEqual([[1]]);
    expect(toasts.toasts()).toEqual([]);
  });

  it('gives up after a few tries', () => {
    let failed = false;
    http.get(URL).subscribe({ error: () => (failed = true) });
    for (let n = 0; n < BUSY_RETRIES; n++) {
      busy();
      vi.advanceTimersByTime(5000);
    }
    expect(failed).toBe(false);
    busy();
    expect(failed).toBe(true);
  });

  it('never asks again for another 503 or a write', () => {
    // `start_failed` will not pass by asking again (retry.ts sends other
    // passing 503s again on its own).
    http.get(URL).subscribe({ error: () => undefined });
    busy({ ...BUSY, code: 'start_failed' });
    http.post(URL, {}).subscribe({ error: () => undefined });
    busy();
    vi.advanceTimersByTime(60_000);
    controller.expectNone(URL);
  });

  it('says once that figures are old, and again only after fresh ones', () => {
    const answer = (age?: string) => {
      http.get(URL).subscribe();
      controller.expectOne(URL).flush([], age ? { headers: { [AGE_HEADER]: age } } : {});
    };
    answer('240');
    answer('300');
    expect(toasts.toasts().map((x) => x.message)).toEqual([
      'Stonks is busy. Some figures here are 4 min old.',
    ]);
    answer();
    answer('10');
    expect(toasts.toasts().at(-1)?.message).toBe(
      'Stonks is busy. Some figures here are up to a minute old.',
    );
  });
});
