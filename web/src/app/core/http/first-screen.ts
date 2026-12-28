import { DOCUMENT } from '@angular/common';
import { type HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { Injectable, InjectionToken, inject } from '@angular/core';
import { from, of, switchMap } from 'rxjs';

import { AuthTokenService } from '../auth/auth-token.service';
import type { FetchLike } from '../jobs/jobs.service';
import { SseParser } from '../jobs/sse-parser';
import { ConnectivityService } from '../pwa/connectivity.service';
import { storedKeys } from '../storage/stored';

/** Today's first reads over one connection (operation `streamFirstScreen`). */
export const FIRST_SCREEN_URL = '/api/console/first-screen';

/** The stream reader (a fake in tests). */
export const FIRST_SCREEN_FETCH = new InjectionToken<FetchLike>('FIRST_SCREEN_FETCH', {
  providedIn: 'root',
  factory: () => (input, init) => globalThis.fetch(input, init),
});

/** A read waits this long for its answer on the stream, then asks on its own. */
export const FIRST_SCREEN_WAIT_MS = 6_000;
/** Answers serve the page while it builds, then every read is a fresh one. */
export const FIRST_SCREEN_KEEP_MS = 5_000;

const PICK_PREFIX = 'stonks.portfolio.';
/** Set next to the HttpOnly session cookie: someone signed in on this browser. */
const SIGNED_IN_COOKIE = 'stonks_csrf';

/** One answer on its way: resolves to the body, or `undefined` for "ask yourself". */
interface Pending {
  readonly answer: Promise<unknown>;
  settle(body: unknown): void;
}

/**
 * Today asks for about 25 small things, and a phone pays a round trip for
 * each. On a page load of Today this opens one stream the server fills with
 * all of them, and `firstScreenInterceptor` hands each answer to the read
 * that asks for it (REQ-API-MOB-1). Services and pages do not know about it.
 *
 * It only ever saves a call. A read the stream does not list, skips or is
 * late with goes to its own route as before, and so does every read once the
 * stream fails. Answers are dropped a few seconds after the stream ends, and
 * at once when the person changes anything or the server says something
 * moved, so a page never shows an answer older than the event that changed it.
 */
@Injectable({ providedIn: 'root' })
export class FirstScreenService {
  private readonly fetchFn = inject(FIRST_SCREEN_FETCH);
  private readonly tokens = inject(AuthTokenService);
  private readonly document = inject(DOCUMENT);
  private readonly connectivity = inject(ConnectivityService);

  private abort: AbortController | null = null;
  private entries = new Map<string, Pending>();
  /** Resolves once the server said which paths it will answer. */
  private listed: Promise<void> | null = null;
  private keep: ReturnType<typeof setTimeout> | null = null;
  private seen: Record<string, string> | null = null;

  /**
   * The console event versions from just before these reads, or null. The
   * event stream starts from them, so it reads a topic again only when it
   * moved since.
   */
  versions(): Record<string, string> | null {
    return this.seen;
  }

  /** Open the stream when this page load is Today for someone signed in. */
  start(): void {
    const token = this.tokens.token();
    if (this.abort || this.document.location?.pathname !== '/') return;
    if (!token && !this.document.cookie.includes(`${SIGNED_IN_COOKIE}=`)) return;
    const abort = (this.abort = new AbortController());
    let list: () => void = () => undefined;
    this.listed = new Promise((resolve) => (list = resolve));
    void this.read(abort.signal, token, list)
      .then(() => {
        if (this.abort !== abort) return;
        this.keep = setTimeout(() => this.forget(), FIRST_SCREEN_KEEP_MS);
      })
      .catch(() => {
        // Offline, signed out or a proxy without streaming: the reads go on their own.
        if (this.abort === abort) this.forget();
      })
      .finally(list);
  }

  /** Drop every answer: something changed, so the next reads must be fresh. */
  forget(): void {
    if (!this.listed) return;
    this.listed = null;
    this.abort?.abort();
    if (this.keep !== null) clearTimeout(this.keep);
    this.keep = null;
    const waiting = [...this.entries.values()];
    this.entries = new Map();
    waiting.forEach((p) => p.settle(undefined));
  }

  /** The answer to this read, or null when the stream has nothing to do with it. */
  take(url: string): Promise<unknown> | null {
    const listed = this.listed;
    if (!listed) return null;
    const key = keyOf(url);
    return within(
      listed.then(() => this.entries.get(key)?.answer),
      FIRST_SCREEN_WAIT_MS,
    );
  }

  private async read(signal: AbortSignal, token: string | null, list: () => void): Promise<void> {
    const headers: Record<string, string> = { Accept: 'text/event-stream' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const pick = this.pickedPortfolio();
    const res = await this.fetchFn(
      FIRST_SCREEN_URL + (pick ? `?portfolio_id=${encodeURIComponent(pick)}` : ''),
      { headers, credentials: 'include', signal, cache: 'no-store' },
    );
    if (!res.ok || !res.body) throw new Error('no first screen stream');
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser();
    for (;;) {
      const { value, done } = await reader.read();
      if (signal.aborted) return;
      if (done) break;
      this.connectivity.answered();
      for (const msg of parser.push(decoder.decode(value, { stream: true }))) {
        const data = JSON.parse(msg.data) as {
          paths?: string[];
          versions?: Record<string, string>;
          path?: string;
          body?: unknown;
        };
        if (msg.event === 'start') {
          this.seen = data.versions ?? null;
          for (const path of data.paths ?? []) this.entries.set(keyOf(path), pending());
          list();
        } else if (msg.event === 'read' && data.path) {
          this.entries.get(keyOf(data.path))?.settle(data.body);
        } else if (msg.event === 'skip' && data.path) {
          this.entries.get(keyOf(data.path))?.settle(undefined);
        }
      }
    }
    // Ended early: whatever is still open is asked for on its own.
    this.entries.forEach((p) => p.settle(undefined));
  }

  /**
   * The picked portfolio before the console knows who is signed in. The pick
   * is stored per person, so it is used only when this browser holds one. A
   * wrong guess costs nothing: those paths match no read.
   */
  private pickedPortfolio(): string | null {
    const picks = storedKeys(PICK_PREFIX);
    return picks.length === 1 ? picks[0].value : null;
  }
}

/**
 * Answers Today's first reads from the stream. Only the contact interceptor
 * sits inside it: the others treat the answer like any other, but a copy kept
 * from the stream is no sign that Stonks still answers (REQ-QUAL-RES-12). The
 * stream itself counts as contact while it arrives. Any write drops what is
 * left.
 */
export const firstScreenInterceptor: HttpInterceptorFn = (req, next) => {
  const screen = inject(FirstScreenService);
  if (req.method !== 'GET') {
    screen.forget();
    return next(req);
  }
  if (req.responseType !== 'json') return next(req);
  const answer = screen.take(req.urlWithParams);
  if (!answer) return next(req);
  return from(answer).pipe(
    switchMap((body) =>
      body === undefined
        ? next(req)
        : // A copy each: two readers of one path never share an object.
          of(new HttpResponse({ status: 200, url: req.url, body: structuredClone(body) })),
    ),
  );
};

/** Path and parameters, whatever order the parameters come in. */
function keyOf(url: string): string {
  const parsed = new URL(url, 'http://console');
  parsed.searchParams.sort();
  return `${parsed.pathname}?${parsed.searchParams}`;
}

function pending(): Pending {
  let settle: (body: unknown) => void = () => undefined;
  const answer = new Promise<unknown>((resolve) => (settle = resolve));
  return { answer, settle };
}

/** `promise`, or `undefined` once `ms` went by. */
function within<T>(promise: Promise<T>, ms: number): Promise<T | undefined> {
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(undefined), ms);
    void promise.then((value) => {
      clearTimeout(timer);
      resolve(value);
    });
  });
}
