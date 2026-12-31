import { DOCUMENT } from '@angular/common';
import {
  DestroyRef,
  Injectable,
  type Signal,
  computed,
  effect,
  inject,
  signal,
} from '@angular/core';

import { LivePricesApi } from '../../api/live-prices.service';
import type { LatestPriceView, LivePriceView } from '../../api/models';
import { parseInstant } from '../format/format';
import { ConsoleEventsService } from './console-events.service';

/**
 * - `live`: made less than a minute ago in market hours.
 * - `earlier`: a price of the day that is older, or from after the close.
 * - `close`: the last stored daily close.
 */
export type PriceState = 'live' | 'earlier' | 'close';

/** The newest price of a ticker, with what a reader needs to trust it. */
export interface LatestPrice {
  readonly ticker: string;
  readonly price: number;
  /** `GBX` for pence, as the market quotes it. Null when unknown. */
  readonly currency: string | null;
  readonly state: PriceState;
  /** When the market made it (`live`, `earlier`), or the close's day. */
  readonly at: string;
  /** Seconds since `at`, for `live`. */
  readonly age: number;
  /** The one venue it comes from, when it is only one. */
  readonly venue: string | null;
  readonly origin: 'stream' | 'broker' | null;
  /** The change since the last close, for a price newer than it. */
  readonly change: number | null;
  readonly close: number | null;
  readonly closeOn: string | null;
}

/** The server keeps a page's tickers for two and a half minutes. */
const ASK_AGAIN_MS = 60_000;
/** Without the event stream the page asks by itself this often. */
const ASK_ALONE_MS = 15_000;
/** Components of one page ask together, after its own reads are out. */
const GATHER_MS = 300;
/** The most tickers one request may name. */
const MAX_TICKERS = 200;

/** A price in the unit the money is counted in: pence become pounds. */
const MINOR_UNITS: Readonly<Record<string, readonly [string, number]>> = {
  GBX: ['GBP', 100],
  ZAC: ['ZAR', 100],
  ILA: ['ILS', 100],
};

export function inMoneyUnit(price: number, currency: string | null): [number, string | null] {
  const minor = currency ? MINOR_UNITS[currency === 'GBp' ? 'GBX' : currency] : undefined;
  return minor ? [price / minor[1], minor[0]] : [price, currency];
}

/** What to show for one ticker at `now` (epoch ms on the server's clock). */
export function latestPrice(
  row: LatestPriceView,
  now: number,
  liveSeconds: number,
): LatestPrice | null {
  const close = row.close ?? null;
  const closeOn = row.close_on ?? null;
  const base = { ticker: row.ticker, currency: row.currency ?? null, close, closeOn };
  const live = row.live;
  const at = live ? parseInstant(live.at)?.getTime() : undefined;
  // A close of the same day or a later one is the newer figure.
  if (live && at !== undefined && !(closeOn && live.at.slice(0, 10) <= closeOn)) {
    const age = Math.max(0, Math.floor((now - at) / 1000));
    return {
      ...base,
      price: live.price,
      state: row.market_open && age < liveSeconds ? 'live' : 'earlier',
      at: live.at,
      age,
      venue: live.venue ?? null,
      origin: live.origin,
      change: close ? live.price / close - 1 : null,
    };
  }
  if (close === null || !closeOn) return null;
  return {
    ...base,
    price: close,
    state: 'close',
    at: closeOn,
    age: 0,
    venue: null,
    origin: null,
    change: null,
  };
}

/**
 * The latest prices of the tickers on screen (REQ-LEAD-LIVE-5). A component
 * says which with `watch()`. The service asks for them together, asks again
 * every minute while the tab is visible, and takes what moves in between
 * from the shared event stream. A price here is for the eye: no figure of
 * yours is worked out from it.
 */
@Injectable({ providedIn: 'root' })
export class LivePricesService {
  private readonly api = inject(LivePricesApi);
  private readonly events = inject(ConsoleEventsService);
  private readonly document = inject(DOCUMENT);

  private readonly rows = signal<ReadonlyMap<string, LatestPriceView>>(new Map());
  private readonly liveSeconds = signal(60);
  /** The server's clock minus this one, in ms. */
  private readonly skew = signal(0);
  private readonly now = signal(Date.now());
  /** Watched tickers with how many components show each. */
  private readonly watched = new Map<string, number>();
  private gather: ReturnType<typeof setTimeout> | null = null;
  private beat: ReturnType<typeof setInterval> | null = null;
  private asked = 0;

  constructor() {
    this.events.onPrices((prices) => this.take(prices));
    const visible = () => {
      if (!this.document.hidden && this.watched.size) this.askSoon();
    };
    this.document.addEventListener('visibilitychange', visible);
    inject(DestroyRef).onDestroy(() => {
      this.document.removeEventListener('visibilitychange', visible);
      this.stop();
    });
  }

  /** Follow `tickers` while the caller lives. Call in an injection context. */
  watch(tickers: Signal<readonly string[]>): void {
    effect((onCleanup) => {
      const names = [...new Set(tickers().map((x) => x.trim().toUpperCase()))].filter(Boolean);
      if (!names.length) return;
      let fresh = false;
      for (const name of names) {
        fresh ||= !this.watched.has(name);
        this.watched.set(name, (this.watched.get(name) ?? 0) + 1);
      }
      if (fresh) this.askSoon();
      this.beat ??= setInterval(() => this.tick(), 1_000);
      onCleanup(() => {
        for (const name of names) {
          const left = (this.watched.get(name) ?? 1) - 1;
          if (left > 0) this.watched.set(name, left);
          else this.watched.delete(name);
        }
        if (!this.watched.size) this.stop();
      });
    });
  }

  /** The newest price of `ticker`, null before the first answer or without any. */
  price(ticker: string): LatestPrice | null {
    const row = this.rows().get(ticker.trim().toUpperCase());
    return row ? latestPrice(row, this.now() + this.skew(), this.liveSeconds()) : null;
  }

  /** `price()` as a signal of one ticker that only changes when it does. */
  of(ticker: Signal<string>): Signal<LatestPrice | null> {
    return computed(() => this.price(ticker()), {
      equal: (a, b) => JSON.stringify(a) === JSON.stringify(b),
    });
  }

  private stop(): void {
    if (this.gather) clearTimeout(this.gather);
    if (this.beat) clearInterval(this.beat);
    this.gather = this.beat = null;
  }

  private tick(): void {
    if (this.document.hidden) return;
    this.now.set(Date.now());
    const wait = this.events.connected() ? ASK_AGAIN_MS : ASK_ALONE_MS;
    if (!this.gather && Date.now() - this.asked >= wait) void this.ask();
  }

  private askSoon(): void {
    this.gather ??= setTimeout(() => {
      this.gather = null;
      void this.ask();
    }, GATHER_MS);
  }

  private async ask(): Promise<void> {
    const names = [...this.watched.keys()].slice(0, MAX_TICKERS);
    if (!names.length) return;
    this.asked = Date.now();
    try {
      const answer = await this.api.latest(names);
      const server = parseInstant(answer.server_time)?.getTime();
      if (server !== undefined) this.skew.set(server - Date.now());
      this.liveSeconds.set(answer.live_seconds);
      this.now.set(Date.now());
      this.rows.update((old) => {
        const next = new Map(old);
        for (const row of answer.prices) next.set(row.ticker, row);
        return next;
      });
    } catch {
      // The page keeps its closes, and what was live ages by itself.
    }
  }

  /** What moved, from the event stream. */
  private take(prices: readonly LivePriceView[]): void {
    const mine = prices.filter((p) => this.rows().has(p.ticker));
    if (!mine.length) return;
    this.now.set(Date.now());
    this.rows.update((old) => {
      const next = new Map(old);
      for (const live of mine) {
        const row = next.get(live.ticker);
        if (row && !(row.live && row.live.at > live.at)) next.set(live.ticker, { ...row, live });
      }
      return next;
    });
  }
}
