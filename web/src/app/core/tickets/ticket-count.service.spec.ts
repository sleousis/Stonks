import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DestroyRef, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { type ConsoleTopic, ConsoleEventsService } from '../live/console-events.service';
import { ToastService } from '../notify/toast.service';
import { LiveRegion } from '../../shared/live-region/live-region';
import { TICKET_NEWS_GAP_MS, TICKET_POLL_MS, TicketCountService } from './ticket-count.service';

const SUMMARY = '/api/tickets/summary';
const DRAFTS = '/api/orders/drafts';

function fakeDestroyRef() {
  const callbacks: (() => void)[] = [];
  const ref = { onDestroy: (c: () => void) => callbacks.push(c) } as unknown as DestroyRef;
  return { ref, destroy: () => callbacks.forEach((c) => c()) };
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  document.dispatchEvent(new Event('visibilitychange'));
}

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

const drafts = (total: number) => ({ items: [], total, limit: 1, offset: 0 });

describe('TicketCountService', () => {
  let http: HttpTestingController;
  let count: TicketCountService;
  let events: ReturnType<typeof fakeEvents>;

  /**
   * Only the poll timer is faked, and tests move it with `poll()`: on the
   * real clock a poll could fire between any two steps of a test.
   */
  const POLL_MS = 1000;
  const poll = (times = 1) => vi.advanceTimersByTime(POLL_MS * times);

  function setup(pollMs: number) {
    events = fakeEvents();
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConsoleEventsService, useValue: events },
        { provide: TICKET_POLL_MS, useValue: pollMs },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    count = TestBed.inject(TicketCountService);
  }

  /** Answer one read: the ticket summary and the suggested orders count. */
  async function answer(tickets: number, suggested = 0) {
    (await nextRequest(http, SUMMARY)).flush({ awaiting_approval: tickets, by_portfolio: {} });
    (await nextRequest(http, DRAFTS)).flush(drafts(suggested));
    await tick();
  }

  function flushAll(waiting: number) {
    for (const req of http.match((r) => r.url === SUMMARY)) {
      req.flush({ awaiting_approval: waiting, by_portfolio: {} });
    }
    for (const req of http.match((r) => r.url === DRAFTS)) req.flush(drafts(0));
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'visible',
    });
  });
  afterEach(() => vi.useRealTimers());

  it('reads the waiting count and polls while the tab is visible', async () => {
    setup(POLL_MS);
    const { ref, destroy } = fakeDestroyRef();
    count.watch(ref);
    await answer(2);
    expect(count.waiting()).toBe(2);
    poll();
    await answer(3);
    expect(count.waiting()).toBe(3);
    destroy();
  });

  it('reads again when tickets or suggested orders moved elsewhere (REQ-UX-XAREA-3)', async () => {
    setup(0);
    const { ref, destroy } = fakeDestroyRef();
    count.watch(ref);
    expect(events.start).toHaveBeenCalled();
    await answer(2);
    events.emit('tickets');
    await answer(1);
    expect(count.waiting()).toBe(1);
    events.emit('drafts');
    await answer(1, 2);
    expect(count.waiting()).toBe(3);
    destroy();
    events.emit('tickets');
    await tick(5);
    expect(http.match((r) => r.url === SUMMARY)).toEqual([]);
  });

  it('rests the poll while the event stream is up', async () => {
    setup(POLL_MS);
    const { ref, destroy } = fakeDestroyRef();
    count.watch(ref);
    await answer(2);
    events.connected.set(true);
    TestBed.tick();
    poll(3);
    await tick(5);
    expect(http.match((r) => r.url === SUMMARY)).toEqual([]);
    events.connected.set(false);
    TestBed.tick();
    await answer(2);
    poll();
    await answer(3);
    expect(count.waiting()).toBe(3);
    destroy();
  });

  it('reads at once when the stream drops: it may have died before a change (REQ-QUAL-LIFT-5)', async () => {
    setup(0);
    const { ref, destroy } = fakeDestroyRef();
    count.watch(ref);
    await answer(2);
    events.connected.set(true);
    TestBed.tick();
    events.connected.set(false);
    TestBed.tick();
    await answer(1);
    expect(count.waiting()).toBe(1);
    // A hidden tab waits: coming back reads anyway.
    events.connected.set(true);
    TestBed.tick();
    setVisibility('hidden');
    events.connected.set(false);
    TestBed.tick();
    await tick(5);
    expect(http.match((r) => r.url === SUMMARY)).toEqual([]);
    destroy();
    setVisibility('visible');
    events.connected.set(true);
    TestBed.tick();
    events.connected.set(false);
    TestBed.tick();
    await tick(5);
    expect(http.match((r) => r.url === SUMMARY)).toEqual([]);
  });

  it('counts suggested orders with the tickets, one inbox (F9)', async () => {
    setup(0);
    const { ref, destroy } = fakeDestroyRef();
    count.watch(ref);
    const req = await nextRequest(http, DRAFTS);
    expect(req.request.urlWithParams).toContain('status=pending');
    (await nextRequest(http, SUMMARY)).flush({ awaiting_approval: 2, by_portfolio: {} });
    req.flush(drafts(3));
    await tick();
    expect(count.waiting()).toBe(5);
    destroy();
  });

  it('pauses while the tab is hidden', async () => {
    setup(POLL_MS);
    const { ref, destroy } = fakeDestroyRef();
    count.watch(ref);
    await answer(1);
    setVisibility('hidden');
    poll(3);
    await tick(5);
    expect(http.match((r) => r.url === SUMMARY).length).toBe(0);
    destroy();
    setVisibility('visible');
    flushAll(1);
  });

  it('keeps the last count when a read fails, without a toast', async () => {
    setup(0);
    const { ref, destroy } = fakeDestroyRef();
    count.watch(ref);
    await answer(4, 1);
    const again = count.refresh();
    (await nextRequest(http, SUMMARY)).flush(null, { status: 500, statusText: 'Server Error' });
    (await nextRequest(http, DRAFTS)).flush(null, { status: 500, statusText: 'Server Error' });
    await again;
    expect(count.waiting()).toBe(5);
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
    destroy();
  });

  it('takes a count the approvals page already knows', () => {
    setup(0);
    count.set(6);
    expect(count.waiting()).toBe(6);
    count.set(2, 3);
    expect(count.waiting()).toBe(5);
    count.set(-1);
    expect(count.waiting()).toBe(0);
  });
  it('never lets a read that started before the page set the count bring the old one back', async () => {
    setup(0);
    void count.refresh();
    const summary = await nextRequest(http, SUMMARY);
    const pending = await nextRequest(http, DRAFTS);
    count.set(0, 0);
    summary.flush({ awaiting_approval: 3, by_portfolio: {} });
    pending.flush(drafts(2));
    await tick();
    expect(count.waiting()).toBe(0);
  });

  describe('says when more orders wait (REQ-UX-A11Y-15)', () => {
    let said: string[];

    /** The clock too: the 30 s gap is measured on it. */
    async function watching(first: number) {
      vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'], now: 1_000_000 });
      setup(0);
      said = [];
      vi.spyOn(TestBed.inject(LiveRegion), 'say').mockImplementation((text, how = 'polite') => {
        said.push(`${how}: ${text}`);
      });
      const { ref, destroy } = fakeDestroyRef();
      count.watch(ref);
      await answer(first);
      return destroy;
    }

    async function moved(tickets: number, suggested = 0) {
      events.emit('tickets');
      await answer(tickets, suggested);
    }

    it('stays quiet on the first load, then says a new one once and politely', async () => {
      const destroy = await watching(2);
      expect(said).toEqual([]);
      await moved(3);
      await moved(3);
      expect(said).toEqual(['polite: 3 orders wait for you.']);
      destroy();
    });

    it('says a first order in the singular, and nothing when one is decided', async () => {
      const destroy = await watching(0);
      await moved(1);
      expect(said).toEqual(['polite: 1 order waits for you.']);
      await moved(0);
      expect(said).toHaveLength(1);
      destroy();
    });

    it('waits 30 s before the next message, then says the count of that moment', async () => {
      const destroy = await watching(0);
      await moved(1);
      vi.useFakeTimers({
        toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout', 'Date'],
        now: 1_000_000 + 5_000,
      });
      const again = count['news'].bind(count);
      again(100, 2);
      again(101, 4);
      expect(said).toHaveLength(1);
      vi.advanceTimersByTime(TICKET_NEWS_GAP_MS - 5_001);
      expect(said).toHaveLength(1);
      vi.advanceTimersByTime(1);
      expect(said).toEqual(['polite: 1 order waits for you.', 'polite: 4 orders wait for you.']);
      again(102, 5);
      again(103, 3);
      vi.advanceTimersByTime(TICKET_NEWS_GAP_MS);
      expect(said).toHaveLength(2);
      destroy();
    });

    it('takes no news from the approvals page, which fills its lists one at a time', async () => {
      const destroy = await watching(3);
      count.set(1, 0);
      count.set(1, 2);
      expect(said).toEqual([]);
      await moved(1, 2);
      expect(said).toEqual([]);
      destroy();
    });
  });
});
