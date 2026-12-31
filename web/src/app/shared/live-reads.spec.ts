import {
  EnvironmentInjector,
  createEnvironmentInjector,
  runInInjectionContext,
  signal,
} from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { CONSOLE_SILENCE_MS } from '../core/live/console-events.service';
import { type ApiState, ConnectivityService } from '../core/pwa/connectivity.service';
import {
  type FakeConsoleEvents,
  fakeConsoleEvents,
  provideFakeConsoleEvents,
} from '../../testing/console-events';
import type { Reloadable } from './auto-refresh';
import { LIVE_POLL_MS, liveReads } from './live-reads';

class FakeResource implements Reloadable {
  readonly loading = signal(false);
  reloads = 0;
  reload() {
    this.reloads++;
    return true;
  }
  isLoading() {
    return this.loading();
  }
  hasValue() {
    return true;
  }
}

function setVisibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  document.dispatchEvent(new Event('visibilitychange'));
}

describe('liveReads (REQ-QUAL-LIFT-5)', () => {
  let events: FakeConsoleEvents;
  let res: FakeResource;
  let page: EnvironmentInjector;
  const online = signal(true);
  const api = signal<ApiState>('ok');

  beforeEach(() => {
    vi.useFakeTimers();
    setVisibility('visible');
    online.set(true);
    api.set('ok');
    events = fakeConsoleEvents();
    res = new FakeResource();
    TestBed.configureTestingModule({
      providers: [
        provideFakeConsoleEvents(events),
        { provide: ConnectivityService, useValue: { online, api } },
      ],
    });
    page = createEnvironmentInjector([], TestBed.inject(EnvironmentInjector));
    runInInjectionContext(page, () => liveReads('follows', () => [res]));
    TestBed.tick();
  });
  afterEach(() => {
    vi.useRealTimers();
    setVisibility('visible');
  });

  it('reads again as soon as the server says the topic moved', () => {
    expect(res.reloads).toBe(0);
    events.emit('follows');
    TestBed.tick();
    expect(res.reloads).toBe(1);
    events.emit('halts');
    TestBed.tick();
    expect(res.reloads).toBe(1);
  });

  it('rests while the stream is up', () => {
    vi.advanceTimersByTime(5 * LIVE_POLL_MS);
    TestBed.tick();
    expect(res.reloads).toBe(0);
  });

  it('shows a change within 30 s, also one from the last silent seconds of a dead stream', () => {
    // The console calls a stream dead after this silence; until then no poll runs.
    const unnoticed = TestBed.inject(CONSOLE_SILENCE_MS);
    expect(unnoticed + LIVE_POLL_MS).toBeLessThan(30_000);
  });

  it('polls while the stream is down', () => {
    events.setConnected(false);
    vi.advanceTimersByTime(LIVE_POLL_MS);
    TestBed.tick();
    expect(res.reloads).toBe(1);
    vi.advanceTimersByTime(LIVE_POLL_MS);
    TestBed.tick();
    expect(res.reloads).toBe(2);
  });

  it('asks nothing while Stonks does not answer: a failed read would take the page away', () => {
    events.setConnected(false);
    api.set('unreachable');
    vi.advanceTimersByTime(3 * LIVE_POLL_MS);
    api.set('ok');
    online.set(false);
    vi.advanceTimersByTime(3 * LIVE_POLL_MS);
    TestBed.tick();
    expect(res.reloads).toBe(0);
  });

  it('a change during a read is read again once that read is done', () => {
    // The answer on its way may be from before the change.
    res.loading.set(true);
    events.emit('follows');
    TestBed.tick();
    expect(res.reloads).toBe(0);
    res.loading.set(false);
    TestBed.tick();
    expect(res.reloads).toBe(1);
  });

  it('a hidden tab reads once when it comes back, however much moved', () => {
    setVisibility('hidden');
    events.emit('follows');
    events.emit('follows');
    TestBed.tick();
    expect(res.reloads).toBe(0);
    setVisibility('visible');
    TestBed.tick();
    expect(res.reloads).toBe(1);
  });

  it('stops with the page', () => {
    page.destroy();
    expect(events.listening('follows')).toBe(0);
    events.setConnected(false);
    vi.advanceTimersByTime(3 * LIVE_POLL_MS);
    expect(res.reloads).toBe(0);
  });
});
