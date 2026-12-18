import { type HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { tap } from 'rxjs';

import { isApiRequest } from './interceptors';

/**
 * A difference smaller than this is the network or the header's whole
 * seconds, not a wrong clock: the device clock is kept as it is.
 */
export const CLOCK_TOLERANCE_MS = 2_000;

/** The browser's clock, swapped in tests. */
export type NowFn = () => number;

/**
 * The server's clock, as the console sees it (REQ-UX-RESIL-10).
 *
 * Every API answer carries the server's `Date`. The difference to the
 * device clock is kept, so countdowns and run times count on the server's
 * time: a phone clock that is minutes off never shows a wrong countdown.
 * A difference within `CLOCK_TOLERANCE_MS` of the one kept is noise and
 * changes nothing, so the clock does not jitter from answer to answer.
 */
@Injectable({ providedIn: 'root' })
export class ServerClockService {
  private readonly offset = signal(0);
  private deviceNow: NowFn = () => Date.now();

  /** Server clock minus device clock, in ms. 0 until an answer says otherwise. */
  readonly offsetMs = this.offset.asReadonly();

  /** The server's time now, in ms since the epoch. */
  now(): number {
    return this.deviceNow() + this.offset();
  }

  /** Tests only: the device clock to read. */
  useDeviceClock(now: NowFn): void {
    this.deviceNow = now;
  }

  /** Learn from an answer's `Date` header, received at device time `receivedAt`. */
  observe(dateHeader: string | null, receivedAt = this.deviceNow()): void {
    if (!dateHeader) return;
    const sent = Date.parse(dateHeader);
    if (Number.isNaN(sent)) return;
    // The header counts whole seconds: the server's time lies within the
    // second it names, so take its middle.
    const sample = sent + 500 - receivedAt;
    if (Math.abs(sample - this.offset()) > CLOCK_TOLERANCE_MS) this.offset.set(sample);
  }
}

/**
 * Answers the service worker may give back from its cache when the network
 * is slow (`dataGroups` in ngsw-config.json): their `Date` is old.
 */
const CACHED_PATHS = /^\/api\/assistant\/conversations(\/|$)/;

/** An answer a cache kept: its `Date` says when it was first sent. */
function fromCache(path: string, res: HttpResponse<unknown>): boolean {
  return res.headers.has('Age') || CACHED_PATHS.test(path);
}

function pathOf(url: string): string {
  try {
    return new URL(url, globalThis.location?.origin ?? 'http://localhost').pathname;
  } catch {
    return url.split('?')[0];
  }
}

/** Reads the server's clock off every API answer (REQ-UX-RESIL-10). */
export const serverClockInterceptor: HttpInterceptorFn = (req, next) => {
  if (!isApiRequest(req)) return next(req);
  const clock = inject(ServerClockService);
  return next(req).pipe(
    tap((event) => {
      if (event instanceof HttpResponse && !fromCache(pathOf(req.url), event)) {
        clock.observe(event.headers.get('Date'));
      }
    }),
  );
};
