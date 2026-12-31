import { DestroyRef, Injectable, InjectionToken, inject, signal } from '@angular/core';

import { AuthTokenService } from '../auth/auth-token.service';
import { FirstScreenService } from '../http/first-screen';
import { SessionService } from '../auth/session.service';
import type { FetchLike } from '../jobs/jobs.service';
import { SseParser } from '../jobs/sse-parser';
import type { LivePriceView } from '../../api/models';

/** What an open console reads again when the server says it moved
 * (REQ-UX-SHELL-15, REQ-QUAL-LIFT-5), and the "Stonks is updating" banner
 * (REQ-OPS-CD-30). `follows` is the signed-in person's own follows. */
export type ConsoleTopic = 'halts' | 'tickets' | 'drafts' | 'follows' | 'update';

/** The server's `TOPICS` (`src/stonks/app/console_events.py`); a test holds them together. */
export const CONSOLE_TOPICS: readonly ConsoleTopic[] = [
  'halts',
  'tickets',
  'drafts',
  'follows',
  'update',
];

/** The server's console event stream (operation `streamConsoleEvents`). */
export const CONSOLE_EVENTS_URL = '/api/console/events';

/** The stream reader (a fake in tests). */
export const CONSOLE_EVENTS_FETCH = new InjectionToken<FetchLike>('CONSOLE_EVENTS_FETCH', {
  providedIn: 'root',
  factory: () => (input, init) => globalThis.fetch(input, init),
});

/** The part of `BroadcastChannel` the tabs talk over. */
export interface ChannelLike {
  postMessage(message: unknown): void;
  onmessage: ((event: { data: unknown }) => void) | null;
  close(): void;
}

/** The part of the Web Locks API that elects the one tab holding the stream. */
export interface LocksLike {
  request(
    name: string,
    options: { signal?: AbortSignal },
    callback: () => Promise<void>,
  ): Promise<unknown>;
}

/** Opens the channel between tabs, or null where the browser has none. */
export const CONSOLE_CHANNEL = new InjectionToken<() => ChannelLike | null>('CONSOLE_CHANNEL', {
  providedIn: 'root',
  factory: () => () =>
    typeof BroadcastChannel === 'function'
      ? (new BroadcastChannel(CHANNEL_NAME) as unknown as ChannelLike)
      : null,
});

/** The browser's Web Locks, or null (every tab then opens its own stream). */
export const CONSOLE_LOCKS = new InjectionToken<LocksLike | null>('CONSOLE_LOCKS', {
  providedIn: 'root',
  factory: () => (globalThis.navigator as { locks?: LocksLike } | undefined)?.locks ?? null,
});

/** First wait before opening the stream again after it failed; doubles up to 30 s. */
export const CONSOLE_RETRY_MS = new InjectionToken<number>('CONSOLE_RETRY_MS', {
  providedIn: 'root',
  factory: () => 2_000,
});

/**
 * The server sends at least a beat every 3 s. A stream silent for this long
 * died without a word (a laptop that slept, a lost network): it counts as
 * disconnected, so listeners poll, and it is opened again (REQ-PORT-HALT-26).
 */
export const CONSOLE_SILENCE_MS = new InjectionToken<number>('CONSOLE_SILENCE_MS', {
  providedIn: 'root',
  factory: () => 7_000,
});

const CHANNEL_NAME = 'stonks.console-events';
const LOCK_NAME = 'stonks.console-events';
const MAX_RETRY_MS = 30_000;

/** Messages between the tabs of one browser. */
type TabMessage =
  | { type: 'change'; topic: ConsoleTopic }
  // Whose prices they are: a tab signed in as someone else drops them.
  | { type: 'prices'; user: string | null; prices: LivePriceView[] }
  | { type: 'state'; connected: boolean }
  | { type: 'hello' };

/**
 * One live connection per browser that tells every open tab when halts,
 * tickets, drafts or the person's follows moved (REQ-UX-SHELL-15,
 * REQ-UX-SHELL-13, REQ-UX-XAREA-3, REQ-QUAL-LIFT-5).
 *
 * A browser allows only 6 connections per host, so several tabs that each
 * held a stream would starve every other request (the console hung with
 * several tabs open). One tab, elected with a Web Lock, reads
 * `GET /api/console/events` and passes each change to the other tabs over a
 * `BroadcastChannel`. When that tab closes its lock is released and the next
 * tab takes over. Without Web Locks every tab reads its own stream.
 *
 * A `prices` event carries the live prices that moved on this person's open
 * pages (REQ-LEAD-LIVE-6). Any other event names a topic only; listeners read
 * it again through the normal API. While no stream is connected (`connected()`
 * false) listeners poll on their own (halts every 8 s, the Approvals badge
 * every 30 s). A page uses `liveReads()`, which listens and polls every 20 s.
 */
@Injectable({ providedIn: 'root' })
export class ConsoleEventsService {
  private readonly fetchFn = inject(CONSOLE_EVENTS_FETCH);
  private readonly openChannel = inject(CONSOLE_CHANNEL);
  private readonly locks = inject(CONSOLE_LOCKS);
  private readonly retryMs = inject(CONSOLE_RETRY_MS);
  private readonly silenceMs = inject(CONSOLE_SILENCE_MS);
  private readonly auth = inject(AuthTokenService);
  private readonly session = inject(SessionService);
  private readonly firstScreen = inject(FirstScreenService);

  private readonly connectedSignal = signal(false);
  private readonly listeners = new Map<ConsoleTopic, Set<() => void>>();
  private readonly priceListeners = new Set<(prices: readonly LivePriceView[]) => void>();
  private channel: ChannelLike | null = null;
  private abort: AbortController | null = null;
  private users = 0;
  /** This tab holds the stream for the browser. */
  private leading = false;
  private versions: Record<string, string> | null = null;

  /** A stream is connected for this browser: changes arrive within seconds. */
  readonly connected = this.connectedSignal.asReadonly();

  constructor() {
    inject(DestroyRef).onDestroy(() => this.stop());
  }

  /** Call `fn` each time `topic` moved. Returns the unsubscribe. */
  on(topic: ConsoleTopic, fn: () => void): () => void {
    let set = this.listeners.get(topic);
    if (!set) this.listeners.set(topic, (set = new Set()));
    set.add(fn);
    return () => set.delete(fn);
  }

  /** Call `fn` with the live prices that moved. Returns the unsubscribe. */
  onPrices(fn: (prices: readonly LivePriceView[]) => void): () => void {
    this.priceListeners.add(fn);
    return () => this.priceListeners.delete(fn);
  }

  /** Keep the shared stream until `destroyRef` goes. Several callers share one. */
  start(destroyRef: DestroyRef): void {
    this.users += 1;
    destroyRef.onDestroy(() => {
      this.users -= 1;
      if (this.users <= 0) this.stop();
    });
    if (this.abort) return;
    const abort = (this.abort = new AbortController());
    this.channel = this.openChannel();
    if (this.channel) {
      this.channel.onmessage = (e) => this.fromTab(e.data as TabMessage);
      this.channel.postMessage({ type: 'hello' } satisfies TabMessage);
    }
    if (this.locks && this.channel) {
      // Waits until this tab holds the lock, then streams until it closes.
      this.locks
        .request(LOCK_NAME, { signal: abort.signal }, () => this.lead(abort.signal))
        .catch(() => undefined);
    } else {
      void this.lead(abort.signal);
    }
  }

  private stop(): void {
    // Tell the other tabs; one of them takes the lock and opens the stream.
    if (this.leading) this.channel?.postMessage({ type: 'state', connected: false });
    this.abort?.abort();
    this.abort = null;
    this.channel?.close();
    this.channel = null;
    this.users = 0;
    this.connectedSignal.set(false);
  }

  /** This tab holds the stream: read it, reconnect after a failure, until aborted. */
  private async lead(signal: AbortSignal): Promise<void> {
    this.leading = true;
    this.connectedSignal.set(false);
    // The tab that held it may have closed without a word: until this one is
    // connected the others must poll, or they would wait for changes that no
    // stream brings (REQ-UX-SHELL-15).
    this.channel?.postMessage({ type: 'state', connected: false } satisfies TabMessage);
    let wait = this.retryMs;
    while (!signal.aborted) {
      let healthy = false;
      // A deputy has no stream: the 30 s poll tells them (REQ-OPS-ABS-2).
      if (this.session.canRead() && this.session.me?.()?.role !== 'deputy') {
        try {
          healthy = await this.read(signal);
        } catch {
          // Offline, signed out, a proxy without streaming: poll until it is back.
        }
      }
      if (signal.aborted) break;
      if (healthy) {
        // The server ended a healthy stream on time: open the next one now.
        wait = this.retryMs;
        continue;
      }
      this.setConnected(false);
      await sleep(wait, signal);
      wait = Math.min(wait * 2, MAX_RETRY_MS);
    }
    this.leading = false;
  }

  /** One stream; true when it delivered `ready` and ended normally. */
  private async read(outer: AbortSignal): Promise<boolean> {
    const watch = silenceWatch(outer, this.silenceMs);
    try {
      return await this.readUntilSilent(watch);
    } finally {
      watch.stop();
    }
  }

  private async readUntilSilent(watch: SilenceWatch): Promise<boolean> {
    const headers: Record<string, string> = { Accept: 'text/event-stream' };
    const token = this.auth.token();
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const res = await watch.within(
      this.fetchFn(CONSOLE_EVENTS_URL, {
        headers,
        credentials: 'include',
        signal: watch.signal,
        cache: 'no-store',
      }),
    );
    if (!res.ok || !res.body) return false;
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser();
    let ready = false;
    try {
      for (;;) {
        const { value, done } = await watch.within(reader.read());
        if (done) return ready;
        for (const msg of parser.push(decoder.decode(value, { stream: true }))) {
          const data = msg.data ? (JSON.parse(msg.data) as Record<string, unknown>) : {};
          if (msg.event === 'ready') {
            ready = true;
            this.setConnected(true);
            const versions = (data['versions'] ?? {}) as Record<string, string>;
            // What moved while no stream was open: since Today's first reads on
            // the first one, or all of it when this page load had none.
            this.versions ??= this.firstScreen.versions();
            for (const topic of CONSOLE_TOPICS) {
              if (!this.versions || this.versions[topic] !== versions[topic]) this.changed(topic);
            }
            this.versions = { ...versions };
          } else if (msg.event === 'change') {
            const topic = data['topic'] as ConsoleTopic;
            if (this.versions && typeof data['version'] === 'string') {
              this.versions[topic] = data['version'];
            }
            this.changed(topic);
          } else if (msg.event === 'prices') {
            const prices = (data['prices'] ?? []) as LivePriceView[];
            this.channel?.postMessage({
              type: 'prices',
              user: this.userId(),
              prices,
            } satisfies TabMessage);
            this.tellPrices(prices);
          } else if (msg.event === 'end') {
            return ready;
          }
        }
      }
    } finally {
      reader.releaseLock?.();
    }
  }

  private changed(topic: ConsoleTopic): void {
    if (!CONSOLE_TOPICS.includes(topic)) return;
    this.channel?.postMessage({ type: 'change', topic } satisfies TabMessage);
    this.dispatch(topic);
  }

  private userId(): string | null {
    return this.session.me?.()?.user_id ?? null;
  }

  private tellPrices(prices: readonly LivePriceView[]): void {
    for (const fn of this.priceListeners) fn(prices);
  }

  private setConnected(connected: boolean): void {
    if (this.connectedSignal() === connected) return;
    this.connectedSignal.set(connected);
    this.channel?.postMessage({ type: 'state', connected } satisfies TabMessage);
  }

  /** A message from another tab of this browser. */
  private fromTab(msg: TabMessage | null): void {
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'change') this.dispatch(msg.topic);
    else if (msg.type === 'prices') {
      if (msg.user === this.userId()) this.tellPrices(msg.prices);
    } else if (msg.type === 'state') this.connectedSignal.set(!!msg.connected);
    else if (msg.type === 'hello' && this.leading && this.connectedSignal()) {
      // A new tab: tell it a stream is already up.
      this.channel?.postMessage({ type: 'state', connected: true } satisfies TabMessage);
    }
  }

  private dispatch(topic: ConsoleTopic): void {
    // Something moved: no read may be answered from before it.
    this.firstScreen.forget();
    for (const fn of this.listeners.get(topic) ?? []) {
      try {
        fn();
      } catch {
        // One listener's failure never stops the others.
      }
    }
  }
}

interface SilenceWatch {
  /** Aborts when the caller stops or the stream fell silent. */
  readonly signal: AbortSignal;
  /** `work`, or a rejection once nothing has come for too long. */
  within<T>(work: Promise<T>): Promise<T>;
  stop(): void;
}

/** Ends a stream that sends nothing for `ms`; each answer starts the wait again. */
function silenceWatch(outer: AbortSignal, ms: number): SilenceWatch {
  const abort = new AbortController();
  const stop = () => abort.abort();
  outer.addEventListener('abort', stop, { once: true });
  if (outer.aborted) stop();
  return {
    signal: abort.signal,
    async within(work) {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const silent = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          stop();
          reject(new Error('the console event stream fell silent'));
        }, ms);
      });
      try {
        return await Promise.race([work, silent]);
      } finally {
        clearTimeout(timer);
        // Aborting rejects the read that lost the race: nobody awaits it.
        work.catch(() => undefined);
      }
    },
    stop() {
      outer.removeEventListener('abort', stop);
    },
  };
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(done, ms);
    signal.addEventListener('abort', done, { once: true });
    function done() {
      clearTimeout(timer);
      signal.removeEventListener('abort', done);
      resolve();
    }
  });
}
