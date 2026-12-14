import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DestroyRef, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { HaltView, MeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { HaltsService } from '../../api/halts.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { TRADER } from '../../../testing/auth-fixtures';
import { book } from '../../../testing/portfolio-fixtures';
import { SessionService } from '../auth/session.service';
import { type ConsoleTopic, ConsoleEventsService } from '../live/console-events.service';
import { PortfolioContextService } from '../portfolio/portfolio-context.service';
import { HALT_POLL_MS, HALT_SETTLE_MS, HaltStateService } from './halt-state.service';

const KILL = {
  id: 1,
  kind: 'kill',
  scope: 'portfolio',
  portfolio_id: 'pf_default',
  user_id: null,
  halt: 'all',
  active: true,
} as HaltView;
const BREAKER = { ...KILL, id: 2, kind: 'drawdown', halt: 'buys' } as HaltView;

/** The console event stream, driven by the test. */
function fakeEvents() {
  const listeners = new Map<ConsoleTopic, Set<() => void>>();
  return {
    connected: signal(false),
    start: vi.fn(),
    on(topic: ConsoleTopic, fn: () => void) {
      if (!listeners.has(topic)) listeners.set(topic, new Set());
      listeners.get(topic)!.add(fn);
      return () => listeners.get(topic)!.delete(fn);
    },
    emit(topic: ConsoleTopic) {
      listeners.get(topic)?.forEach((fn) => fn());
    },
  };
}

describe('HaltStateService', () => {
  let http: HttpTestingController;
  let state: HaltStateService;
  let destroy: () => void;
  let events: ReturnType<typeof fakeEvents>;
  const canRead = signal(true);
  const me = signal<MeView | null>(TRADER);
  const options = signal([book({ id: 'pf_default', name: 'Main book', is_default: true })]);
  const current = signal<ReturnType<typeof options>[number] | null>(options()[0]);

  const halts = (x: { url: string }) => x.url.split('?')[0] === '/api/halts';
  /** Fire the poll interval once; only setInterval is faked, so requests still flow. */
  const poll = () => vi.advanceTimersByTime(5);

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    canRead.set(true);
    events = fakeEvents();
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConsoleEventsService, useValue: events },
        { provide: HALT_POLL_MS, useValue: 5 },
        { provide: SessionService, useValue: { canRead, me } },
        { provide: PortfolioContextService, useValue: { options, current } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    state = TestBed.inject(HaltStateService);
    const callbacks: (() => void)[] = [];
    destroy = () => callbacks.forEach((c) => c());
    state.watch({ onDestroy: (c: () => void) => callbacks.push(c) } as unknown as DestroyRef);
  });

  afterEach(() => {
    destroy();
    vi.useRealTimers();
  });

  it('keeps the active kill switches and polls again', async () => {
    const req = await nextRequest(http, '/api/halts');
    expect(req.request.urlWithParams).toContain('include_cleared=false');
    req.flush(page([KILL, BREAKER]));
    await tick();
    expect(state.active().length).toBe(2);
    expect(state.kills().map((k) => k.id)).toEqual([1]);
    expect(state.killOn()).toBe(true);

    // The next poll clears it.
    poll();
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    expect(state.kills()).toEqual([]);
    expect(state.killOn()).toBe(false);
  });

  it('keeps the last state when a read fails', async () => {
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    poll();
    (await nextRequest(http, '/api/halts')).flush(
      { title: 'x', status: 500 },
      { status: 500, statusText: 'err' },
    );
    await tick();
    expect(state.kills().length).toBe(1);
  });

  it('says the halt state is unknown when a read fails, never clear (REQ-PORT-UX-12)', async () => {
    expect(state.status()).toBe('loading');
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    expect(state.status()).toBe('known');
    const readAt = state.readAt();
    expect(readAt).not.toBeNull();
    poll();
    (await nextRequest(http, '/api/halts')).flush(
      { title: 'x', status: 500 },
      { status: 500, statusText: 'err' },
    );
    await tick();
    expect(state.status()).toBe('unknown');
    // The last good read keeps its time, so the rail can say how old it is.
    expect(state.readAt()).toBe(readAt);
    poll();
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    expect(state.status()).toBe('known');
  });

  it('turns unknown at once when the browser goes offline, and reads again when back (REQ-UX-RESIL-2)', async () => {
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    globalThis.dispatchEvent(new Event('offline'));
    expect(state.status()).toBe('unknown');
    // The last known halt stays on screen.
    expect(state.killOn()).toBe(true);
    globalThis.dispatchEvent(new Event('online'));
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    expect(state.status()).toBe('known');
    expect(state.killOn()).toBe(false);
  });

  it('stays unknown when a read sent before going offline answers after it (REQ-UX-RESIL-2)', async () => {
    const early = await nextRequest(http, '/api/halts');
    globalThis.dispatchEvent(new Event('offline'));
    early.flush(page([]));
    await tick();
    expect(state.status()).toBe('unknown');
    globalThis.dispatchEvent(new Event('online'));
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    expect(state.status()).toBe('known');
  });

  it('keeps the receipt of a stop only while that halt is active (REQ-UX-SAFE-11)', async () => {
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    state.add(KILL, 'Trading stopped for Main book.');
    expect(state.receipt()).toBe('Trading stopped for Main book.');
    events.emit('halts');
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    expect(state.receipt()).toBeNull();
  });

  it('follows the cancels of a stop until each has its result (REQ-PORT-HALT-9)', async () => {
    const cancel = (status: string) => ({
      client_id: 'o1',
      portfolio_id: 'pf_default',
      ticker: 'AAPL.US',
      side: 'buy',
      quantity: 5,
      next_step: null,
      status,
      at: new Date().toISOString(),
    });
    const kill = (status: string) => ({ ...KILL, cancels: [cancel(status)] }) as HaltView;
    events.connected.set(true); // the event stream says nothing about a cancel
    (await nextRequest(http, '/api/halts')).flush(page([kill('waiting')]));
    await tick();
    state.add(kill('waiting'), 'Trading stopped for Main book.');
    expect(state.receipt()).toBe(
      'Trading stopped for Main book. 1 order at your broker is being cancelled.',
    );
    vi.advanceTimersByTime(TestBed.inject(HALT_SETTLE_MS));
    (await nextRequest(http, '/api/halts')).flush(page([kill('confirmed')]));
    await tick();
    expect(state.receipt()).toBe(
      'Trading stopped for Main book. 1 order at your broker is cancelled.',
    );
    // Settled: nothing more to ask.
    vi.advanceTimersByTime(TestBed.inject(HALT_SETTLE_MS) * 3);
    await tick();
    expect(http.match(halts)).toEqual([]);
  });

  it('polls within 10 s of a halt elsewhere, and reads at once when the stream drops (REQ-PORT-HALT-26)', async () => {
    (await nextRequest(http, '/api/halts')).flush(page([]));
    events.connected.set(true);
    TestBed.tick();
    await tick();
    expect(http.match(halts)).toEqual([]);
    events.connected.set(false);
    TestBed.tick();
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    expect(state.killOn()).toBe(true);
    TestBed.resetTestingModule();
    expect(TestBed.inject(HALT_POLL_MS)).toBeLessThan(10_000);
  });

  it('skips a poll while a read is still in flight', async () => {
    const first = await nextRequest(http, '/api/halts');
    poll();
    poll();
    await tick(5);
    expect(http.match(halts)).toEqual([]);
    first.flush(page([]));
    await tick();
    poll();
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    expect(state.kills().length).toBe(1);
  });

  it('reads nothing while signed out, then reads once signed in (BUG-1)', async () => {
    (await nextRequest(http, '/api/halts')).flush(page([]));
    canRead.set(false);
    TestBed.tick();
    poll();
    poll();
    await tick(5);
    expect(http.match(halts)).toEqual([]);
    canRead.set(true);
    TestBed.tick();
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    expect(state.kills().length).toBe(1);
  });

  it('turns red only for halts on the picked portfolio; others are a neutral count (ux-ease)', async () => {
    const side = book({ id: 'pf_side', name: 'Side book' });
    options.set([options()[0], side]);
    current.set(options()[0]);
    const other = { ...KILL, id: 7, portfolio_id: 'pf_side' } as HaltView;
    (await nextRequest(http, '/api/halts')).flush(page([other]));
    await tick();
    expect(state.active().length).toBe(1);
    expect(state.killOn()).toBe(false);
    expect(state.kills()).toEqual([]);
    expect(state.summary()).toBeNull();
    expect(state.others().map((h) => h.id)).toEqual([7]);
    expect(state.othersText()).toBe('1 other portfolio stopped');
    // Pick the stopped portfolio: now it is this one's halt.
    current.set(side);
    expect(state.killOn()).toBe(true);
    expect(state.summary()!.text).toContain('Portfolio Side book');
    expect(state.othersText()).toBeNull();
    options.set([options()[0]]);
    current.set(options()[0]);
  });

  it('reads again at once when the event stream says halts moved (REQ-UX-SHELL-15)', async () => {
    expect(events.start).toHaveBeenCalledTimes(1);
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    events.emit('tickets');
    await tick(5);
    expect(http.match(halts)).toEqual([]);
    events.emit('halts');
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    expect(state.killOn()).toBe(true);
  });

  it('rests the poll while the event stream is up, and polls while it is down (REQ-UX-SHELL-13)', async () => {
    (await nextRequest(http, '/api/halts')).flush(page([]));
    await tick();
    events.connected.set(true);
    poll();
    poll();
    await tick(5);
    expect(http.match(halts)).toEqual([]);
    events.connected.set(false);
    poll();
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    expect(state.kills().length).toBe(1);
  });

  it('falls back to a 30 s poll by default', () => {
    TestBed.resetTestingModule();
    expect(TestBed.inject(HALT_POLL_MS)).toBe(30_000);
  });

  it('names the portfolio in the summary, never its id (UX-17)', async () => {
    (await nextRequest(http, '/api/halts')).flush(page([KILL]));
    await tick();
    expect(state.summary()!.text).toContain('Portfolio Main book');
    expect(state.summary()!.text).not.toContain('pf_');
  });
});

describe('HaltStateService sequence guard (UX-52)', () => {
  it('out-of-order refreshes keep the newest', async () => {
    const answers: ((v: HaltView[]) => void)[] = [];
    TestBed.configureTestingModule({
      providers: [
        { provide: HALT_POLL_MS, useValue: 0 },
        { provide: SessionService, useValue: { canRead: () => true, me: () => TRADER } },
        { provide: PortfolioContextService, useValue: { options: () => [] } },
        {
          provide: HaltsService,
          useValue: {
            list: () => new Promise<HaltView[]>((resolve) => answers.push(resolve)),
          },
        },
      ],
    });
    const state = TestBed.inject(HaltStateService);
    const older = state.refresh(); // started while the kill switch was on
    const newer = state.refresh(); // started after it was resumed
    answers[1]([]);
    await newer;
    answers[0]([KILL]);
    await older;
    expect(state.active()).toEqual([]);
    expect(state.killOn()).toBe(false);
  });
});
