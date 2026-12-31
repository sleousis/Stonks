import { DestroyRef, EnvironmentInjector, createEnvironmentInjector, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { tick } from '../../../testing/http';
import { AuthTokenService } from '../auth/auth-token.service';
import { SessionService } from '../auth/session.service';
import { FirstScreenService } from '../http/first-screen';
import type { FetchLike } from '../jobs/jobs.service';
import {
  CONSOLE_CHANNEL,
  CONSOLE_EVENTS_FETCH,
  CONSOLE_EVENTS_URL,
  CONSOLE_LOCKS,
  CONSOLE_RETRY_MS,
  CONSOLE_SILENCE_MS,
  type ChannelLike,
  ConsoleEventsService,
  type LocksLike,
} from './console-events.service';

/** A stream body the test pushes events into, and closes. */
function pushBody() {
  const encoder = new TextEncoder();
  const queue: string[] = [];
  let wake: (() => void) | null = null;
  let closed = false;
  const body = {
    getReader: () =>
      ({
        read: async () => {
          while (!queue.length && !closed) await new Promise<void>((r) => (wake = r));
          const next = queue.shift();
          return next === undefined
            ? { done: true, value: undefined }
            : { done: false, value: encoder.encode(next) };
        },
        releaseLock: () => undefined,
      }) as unknown as ReadableStreamDefaultReader<Uint8Array>,
  };
  return {
    body,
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

/** Channels of one fake browser: a message reaches every other open channel. */
function fakeBrowser() {
  const open = new Set<ChannelLike>();
  const make = (): ChannelLike => {
    const ch: ChannelLike = {
      onmessage: null,
      postMessage(message) {
        for (const other of open) if (other !== ch) other.onmessage?.({ data: message });
      },
      close() {
        open.delete(ch);
      },
    };
    open.add(ch);
    return ch;
  };
  // One exclusive lock: holders queue in order, aborted waiters drop out.
  let held: Promise<unknown> = Promise.resolve();
  const locks: LocksLike = {
    request(_name, options, callback) {
      const run = held.then(() => (options.signal?.aborted ? undefined : callback()));
      held = run.catch(() => undefined);
      return run;
    },
  };
  return { make, locks, open };
}

function destroyRef() {
  const callbacks: (() => void)[] = [];
  return {
    ref: { onDestroy: (c: () => void) => callbacks.push(c) } as unknown as DestroyRef,
    destroy: () => callbacks.splice(0).forEach((c) => c()),
  };
}

/** One browser tab: its own injector, so each tab has its own service. */
function tab(browser: ReturnType<typeof fakeBrowser>, fetchFn: FetchLike, silenceMs = 5_000) {
  const injector = createEnvironmentInjector(
    [
      ConsoleEventsService,
      AuthTokenService,
      { provide: CONSOLE_EVENTS_FETCH, useValue: fetchFn },
      { provide: CONSOLE_CHANNEL, useValue: browser.make },
      { provide: CONSOLE_LOCKS, useValue: browser.locks },
      { provide: CONSOLE_RETRY_MS, useValue: 5 },
      { provide: CONSOLE_SILENCE_MS, useValue: silenceMs },
      { provide: SessionService, useValue: { canRead: signal(true) } },
    ],
    TestBed.inject(EnvironmentInjector),
  );
  return { events: injector.get(ConsoleEventsService), injector };
}

describe('ConsoleEventsService', () => {
  beforeEach(() => sessionStorage.clear());

  it('reads one stream and tells listeners which topic moved', async () => {
    const stream = pushBody();
    const fetchFn = vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: stream.body }));
    const { events } = tab(fakeBrowser(), fetchFn);
    const halts = vi.fn();
    const tickets = vi.fn();
    events.on('halts', halts);
    events.on('tickets', tickets);
    const life = destroyRef();
    events.start(life.ref);
    await tick();
    expect(fetchFn).toHaveBeenCalledTimes(1);
    expect(fetchFn.mock.calls[0][0]).toBe(CONSOLE_EVENTS_URL);
    expect(fetchFn.mock.calls[0][1].credentials).toBe('include');
    expect(events.connected()).toBe(false);

    stream.push('ready', { versions: { halts: 'a', tickets: 't', drafts: 'd' } });
    await tick();
    expect(events.connected()).toBe(true);
    // The first ready reads every topic (what moved before the stream opened).
    expect(halts).toHaveBeenCalledTimes(1);
    expect(tickets).toHaveBeenCalledTimes(1);

    stream.push('change', { topic: 'halts', version: 'b' });
    await tick();
    expect(halts).toHaveBeenCalledTimes(2);
    expect(tickets).toHaveBeenCalledTimes(1);
    life.destroy();
    stream.close();
  });

  it('sends the API token as a header, never in the URL', async () => {
    const stream = pushBody();
    const fetchFn = vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: stream.body }));
    const { events, injector } = tab(fakeBrowser(), fetchFn);
    injector.get(AuthTokenService).setToken('secret-token');
    const life = destroyRef();
    events.start(life.ref);
    await tick();
    expect(fetchFn.mock.calls[0][0]).toBe(CONSOLE_EVENTS_URL);
    expect(fetchFn.mock.calls[0][1].headers['Authorization']).toBe('Bearer secret-token');
    life.destroy();
    stream.close();
  });

  it('after a reconnect reads only the topics that moved meanwhile', async () => {
    const first = pushBody();
    const second = pushBody();
    const bodies = [first, second];
    const fetchFn = vi.fn<FetchLike>(async () => ({
      ok: true,
      status: 200,
      body: bodies.shift()!.body,
    }));
    const { events } = tab(fakeBrowser(), fetchFn);
    const halts = vi.fn();
    const drafts = vi.fn();
    events.on('halts', halts);
    events.on('drafts', drafts);
    const life = destroyRef();
    events.start(life.ref);
    await tick();
    first.push('ready', { versions: { halts: 'a', tickets: 't', drafts: 'd' } });
    first.push('end', { reason: 'timeout' });
    first.close();
    await tick(5);
    second.push('ready', { versions: { halts: 'a', tickets: 't', drafts: 'd2' } });
    await tick();
    expect(fetchFn).toHaveBeenCalledTimes(2);
    expect(halts).toHaveBeenCalledTimes(1);
    expect(drafts).toHaveBeenCalledTimes(2);
    expect(events.connected()).toBe(true);
    life.destroy();
    second.close();
  });

  it('reads only what moved since the first reads of Today (REQ-API-MOB-1)', async () => {
    const stream = pushBody();
    const { events, injector } = tab(
      fakeBrowser(),
      vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: stream.body })),
    );
    const firstScreen = injector.get(FirstScreenService);
    vi.spyOn(firstScreen, 'versions').mockReturnValue({ halts: 'a', tickets: 't', drafts: 'd' });
    const forget = vi.spyOn(firstScreen, 'forget');
    const halts = vi.fn();
    const drafts = vi.fn();
    events.on('halts', halts);
    events.on('drafts', drafts);
    const life = destroyRef();
    events.start(life.ref);
    await tick();
    stream.push('ready', { versions: { halts: 'b', tickets: 't', drafts: 'd' } });
    await tick();
    expect(halts).toHaveBeenCalledTimes(1);
    expect(drafts).not.toHaveBeenCalled();
    // A read after a change never gets an answer from before it.
    expect(forget).toHaveBeenCalled();
    life.destroy();
    stream.close();
  });

  it('is not connected while the stream fails, and tries again', async () => {
    const fetchFn = vi.fn<FetchLike>(async () => ({ ok: false, status: 503, body: null }));
    const { events } = tab(fakeBrowser(), fetchFn);
    const life = destroyRef();
    events.start(life.ref);
    await tick(30);
    expect(events.connected()).toBe(false);
    expect(fetchFn.mock.calls.length).toBeGreaterThan(1);
    life.destroy();
    const calls = fetchFn.mock.calls.length;
    await tick(40);
    expect(fetchFn.mock.calls.length).toBe(calls);
  });

  it('counts a silent stream as lost and opens it again (REQ-PORT-HALT-26)', async () => {
    const dead = pushBody();
    const next = pushBody();
    const bodies = [dead, next];
    const signals: (AbortSignal | undefined)[] = [];
    const fetchFn = vi.fn<FetchLike>(async (_url, init) => {
      signals.push((init as { signal?: AbortSignal }).signal);
      return { ok: true, status: 200, body: bodies.shift()!.body };
    });
    const { events } = tab(fakeBrowser(), fetchFn, 60);
    const halts = vi.fn();
    events.on('halts', halts);
    const life = destroyRef();
    events.start(life.ref);
    await tick();
    dead.push('ready', { versions: { halts: 'a', tickets: 't', drafts: 'd' } });
    await tick(30);
    dead.push('beat', {});
    await tick(40);
    // A beat keeps it alive.
    expect(events.connected()).toBe(true);
    expect(fetchFn).toHaveBeenCalledTimes(1);
    await tick(60);
    expect(signals[0]?.aborted).toBe(true);
    expect(fetchFn).toHaveBeenCalledTimes(2);
    expect(events.connected()).toBe(false);
    next.push('ready', { versions: { halts: 'b', tickets: 't', drafts: 'd' } });
    await tick();
    expect(events.connected()).toBe(true);
    expect(halts).toHaveBeenCalledTimes(2);
    life.destroy();
    next.close();
  });

  it('notices a dead connection before a halt could be 10 s old', () => {
    expect(TestBed.inject(CONSOLE_SILENCE_MS)).toBeLessThan(8_000);
  });

  it('passes live prices to every tab of the same person (REQ-LEAD-LIVE-6)', async () => {
    const stream = pushBody();
    const fetchFn = vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: stream.body }));
    const browser = fakeBrowser();
    const tabs = [tab(browser, fetchFn), tab(browser, fetchFn)];
    const heard = tabs.map(({ events }) => {
      const fn = vi.fn();
      events.onPrices(fn);
      events.start(destroyRef().ref);
      return fn;
    });
    await tick();
    const prices = [{ ticker: 'UP.US', price: 211, at: '2026-09-28T14:30:00Z', origin: 'stream' }];
    stream.push('ready', { versions: {} });
    stream.push('prices', { prices });
    await tick(5);
    for (const fn of heard) expect(fn.mock.calls).toEqual([[prices]]);
    // a tab signed in as someone else never hears them
    for (const channel of browser.open) {
      channel.onmessage?.({ data: { type: 'prices', user: 'someone-else', prices } });
    }
    for (const fn of heard) expect(fn).toHaveBeenCalledTimes(1);
    stream.close();
  });

  it('shares one stream across the tabs of a browser, and hands it over', async () => {
    const browser = fakeBrowser();
    const streamA = pushBody();
    const streamB = pushBody();
    const fetchA = vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: streamA.body }));
    const fetchB = vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: streamB.body }));
    const { events: a } = tab(browser, fetchA);
    const lifeA = destroyRef();
    a.start(lifeA.ref);
    await tick();
    streamA.push('ready', { versions: { halts: 'a', tickets: 't', drafts: 'd' } });
    await tick();

    const { events: b } = tab(browser, fetchB);
    const haltsB = vi.fn();
    b.on('halts', haltsB);
    const lifeB = destroyRef();
    b.start(lifeB.ref);
    await tick();
    // The second tab opens no stream of its own: tab A holds it.
    expect(fetchB).not.toHaveBeenCalled();
    expect(b.connected()).toBe(true);

    streamA.push('change', { topic: 'halts', version: 'b' });
    await tick();
    expect(haltsB).toHaveBeenCalledTimes(1);

    // Tab A closes: tab B takes the lock and opens the stream.
    lifeA.destroy();
    streamA.close();
    await tick(5);
    expect(fetchB).toHaveBeenCalledTimes(1);
    streamB.push('ready', { versions: { halts: 'b', tickets: 't', drafts: 'd' } });
    await tick();
    expect(b.connected()).toBe(true);
    lifeB.destroy();
    streamB.close();
  });

  it('tells the other tabs when the tab that takes over cannot open the stream', async () => {
    const browser = fakeBrowser();
    const stream = pushBody();
    const down = vi.fn<FetchLike>(async () => ({ ok: false, status: 503, body: null }));
    const { events: a } = tab(
      browser,
      vi.fn<FetchLike>(async () => ({ ok: true, status: 200, body: stream.body })),
    );
    const lifeA = destroyRef();
    a.start(lifeA.ref);
    await tick();
    stream.push('ready', { versions: {} });
    await tick();
    const others = [tab(browser, down), tab(browser, down)].map(({ events }) => {
      const life = destroyRef();
      events.start(life.ref);
      return { events, life };
    });
    await tick();
    expect(others.map((o) => o.events.connected())).toEqual([true, true]);

    // The leading tab dies without a word: no goodbye reaches the others.
    for (const channel of [...browser.open].slice(0, 1)) channel.postMessage = () => undefined;
    lifeA.destroy();
    stream.close();
    await tick(10);
    expect(down).toHaveBeenCalled();
    // Both poll now, the tab that waits for its turn too.
    expect(others.map((o) => o.events.connected())).toEqual([false, false]);
    others.forEach((o) => o.life.destroy());
  });
});
