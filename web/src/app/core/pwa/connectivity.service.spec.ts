import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DestroyRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { API_PROBE, type ApiState, ConnectivityService } from './connectivity.service';

describe('ConnectivityService', () => {
  it('follows the online and offline events', () => {
    const svc = TestBed.inject(ConnectivityService);
    const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    window.dispatchEvent(new Event('offline'));
    expect(svc.online()).toBe(false);
    onLine.mockReturnValue(true);
    window.dispatchEvent(new Event('online'));
    expect(svc.online()).toBe(true);
    onLine.mockRestore();
  });

  it('the network coming back counts as answering again, once (REQ-UX-RESIL-1)', () => {
    const svc = TestBed.inject(ConnectivityService);
    const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    window.dispatchEvent(new Event('offline'));
    expect(svc.restored()).toBe(0);
    onLine.mockReturnValue(true);
    window.dispatchEvent(new Event('online'));
    window.dispatchEvent(new Event('online'));
    expect(svc.restored()).toBe(1);
    onLine.mockRestore();
  });

  describe('watching Stonks (REQ-QUAL-RES-12)', () => {
    let answer: ApiState;
    let takes: number;
    let probe: ReturnType<typeof vi.fn<() => Promise<ApiState>>>;
    let svc: ConnectivityService;
    let active: boolean;

    beforeEach(() => {
      vi.useFakeTimers();
      answer = 'ok';
      takes = 0;
      active = true;
      probe = vi.fn(
        () => new Promise<ApiState>((resolve) => setTimeout(() => resolve(answer), takes)),
      );
      TestBed.configureTestingModule({
        providers: [
          provideRouter([]),
          ...provideApi(),
          provideHttpClientTesting(),
          { provide: API_PROBE, useValue: probe },
        ],
      });
      svc = TestBed.inject(ConnectivityService);
      svc.watch(TestBed.inject(DestroyRef), () => active);
    });

    afterEach(() => {
      TestBed.resetTestingModule();
      vi.useRealTimers();
    });

    it('says within 10 s that nothing answers, and since when', async () => {
      const last = Date.now();
      answer = 'unreachable';
      await vi.advanceTimersByTimeAsync(10_000);
      expect(svc.api()).toBe('unreachable');
      expect(svc.lostAt()).toBe(last);
    });

    it('says within 10 s that Stonks is too busy, even when each question runs out of time', async () => {
      answer = 'busy';
      takes = 3_000;
      await vi.advanceTimersByTimeAsync(10_000);
      expect(svc.api()).toBe('busy');
    });

    it('lets one bad answer pass', async () => {
      answer = 'unreachable';
      await vi.advanceTimersByTimeAsync(3_100);
      answer = 'ok';
      await vi.advanceTimersByTimeAsync(7_000);
      expect(svc.api()).toBe('ok');
      expect(svc.restored()).toBe(0);
    });

    it('comes back on its own, once', async () => {
      answer = 'unreachable';
      await vi.advanceTimersByTimeAsync(10_000);
      answer = 'ok';
      await vi.advanceTimersByTimeAsync(4_000);
      expect(svc.api()).toBe('ok');
      expect(svc.lostAt()).toBeNull();
      expect(svc.restored()).toBe(1);
    });

    it('asks nothing while a page without figures shows', async () => {
      active = false;
      await vi.advanceTimersByTimeAsync(30_000);
      expect(probe).not.toHaveBeenCalled();
    });

    it('asks nothing while API calls are answered, an error included', async () => {
      const http = TestBed.inject(HttpClient);
      const controller = TestBed.inject(HttpTestingController);
      for (let i = 0; i < 5; i++) {
        http.post('/api/x', {}).subscribe({ error: () => undefined });
        controller
          .expectOne('/api/x')
          .flush({ title: 'No', status: 422 }, { status: 422, statusText: 'x' });
        await vi.advanceTimersByTimeAsync(2_000);
      }
      expect(probe).not.toHaveBeenCalled();
    });

    it('asks at once after a call that got no answer', async () => {
      TestBed.inject(HttpClient)
        .post('/api/x', {})
        .subscribe({ error: () => undefined });
      TestBed.inject(HttpTestingController)
        .expectOne('/api/x')
        .error(new ProgressEvent('error'), { status: 0 });
      await vi.advanceTimersByTimeAsync(1);
      expect(probe).toHaveBeenCalledOnce();
    });
  });

  describe('the question itself', () => {
    const ask = (respond: () => Promise<Response>) => {
      const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(respond);
      return TestBed.inject(API_PROBE)().finally(() => fetch.mockRestore());
    };
    const response = (status: number, type: string) =>
      new Response('x', { status, headers: { 'content-type': type } });

    it('tells an answer, a busy server and a proxy without a server apart', async () => {
      expect(await ask(async () => response(200, 'application/json'))).toBe('ok');
      expect(await ask(async () => response(503, 'application/problem+json'))).toBe('busy');
      expect(await ask(async () => response(502, 'text/html'))).toBe('unreachable');
      expect(await ask(() => Promise.reject(new TypeError('Failed to fetch')))).toBe('unreachable');
    });
  });
});
