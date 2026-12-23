import { Injectable, computed, inject, signal } from '@angular/core';

import type { WatchlistView } from '../../api/models';
import { WatchlistsService } from '../../api/watchlists.service';
import { msg, t } from '../i18n/translate';
import { readStored, stringCodec, writeStored } from '../storage/stored';

const STORAGE_KEY = 'stonks.watchlist';
/** The name of the list a first Watch tap starts. */
const FIRST_LIST = msg('Watchlist');

/**
 * Your watchlists and the one picked as a filter (Today, the charts). The
 * pick is remembered per browser and dropped when the list is gone. Null
 * means "every ticker". Loading never throws: without the route, or signed
 * out, the list is simply empty.
 */
@Injectable({ providedIn: 'root' })
export class WatchlistContextService {
  private readonly api = inject(WatchlistsService);
  private readonly listSignal = signal<WatchlistView[]>([]);
  private readonly stateSignal = signal<'idle' | 'loading' | 'ready' | 'failed'>('idle');
  private readonly chosen = signal<string | null>(readPick());
  private loading: Promise<void> | null = null;

  readonly lists = this.listSignal.asReadonly();
  readonly state = this.stateSignal.asReadonly();
  /** The picked list, once loaded and still there. */
  readonly selected = computed<WatchlistView | null>(() => {
    const id = this.chosen();
    return (id && this.listSignal().find((w) => w.id === id)) || null;
  });
  readonly selectedId = computed(() => this.selected()?.id ?? null);
  /** Tickers of the picked list, or null for no filter. */
  readonly tickers = computed<ReadonlySet<string> | null>(() => {
    const w = this.selected();
    return w ? new Set(w.tickers) : null;
  });

  /** The list a Watch tap adds to: the picked list, else your first one (REQ-UX-NAV-10). */
  readonly target = computed<WatchlistView | null>(
    () => this.selected() ?? this.listSignal()[0] ?? null,
  );

  /** Does the Watch target list hold `ticker`? */
  watching(ticker: string): boolean {
    return this.target()?.tickers.includes(ticker.trim().toUpperCase()) ?? false;
  }

  /**
   * One tap on Watch: add `ticker` to the target list, or take it off when
   * the button said it is on it. With no list yet it starts one. Says which
   * list changed, so the button can tell the reader.
   *
   * A save replaces the whole list, so the tap goes onto the lists as they
   * are now, never onto a copy read earlier: a change made on another device
   * stays, and a list that could not be read is never taken for "no list"
   * (the read rejects and nothing is written).
   */
  async toggleWatch(ticker: string): Promise<{ added: boolean; list: string }> {
    const name = ticker.trim().toUpperCase();
    // What the button said when it was tapped: the tap means the opposite.
    const shown = this.target();
    const watched = this.watching(name);
    await this.loading;
    this.listSignal.set(await this.api.list(true));
    this.stateSignal.set('ready');
    if (shown && watched) return this.unwatch(name, shown);
    const list = this.target();
    if (!list) {
      const made = await this.api.create({ name: t(FIRST_LIST), tickers: [name] });
      this.listSignal.update((lists) => [...lists, made]);
      return { added: true, list: made.name };
    }
    if (!list.tickers.includes(name)) await this.save(list.id, [...list.tickers, name]);
    return { added: true, list: list.name };
  }

  /** Take `name` off the list the button showed, if that list still holds it. */
  private async unwatch(
    name: string,
    shown: WatchlistView,
  ): Promise<{ added: boolean; list: string }> {
    const list = this.listSignal().find((w) => w.id === shown.id);
    if (list?.tickers.includes(name)) {
      await this.save(
        list.id,
        list.tickers.filter((x) => x !== name),
      );
    }
    return { added: false, list: list?.name ?? shown.name };
  }

  private async save(id: string, tickers: string[]): Promise<void> {
    const saved = await this.api.update(id, { tickers });
    this.listSignal.update((lists) => lists.map((w) => (w.id === saved.id ? saved : w)));
  }

  /** Read the lists once (`force` reads again). */
  load(force = false): Promise<void> {
    if (!force && this.stateSignal() !== 'idle') return this.loading ?? Promise.resolve();
    this.loading ??= this.fetch().finally(() => (this.loading = null));
    return this.loading;
  }

  select(id: string | null): void {
    const value = id || null;
    this.chosen.set(value);
    writePick(value);
  }

  /** Keep a ticker when no list is picked, or when the list holds it. */
  keeps(ticker: string): boolean {
    const set = this.tickers();
    return !set || set.has(ticker.toUpperCase());
  }

  private async fetch(): Promise<void> {
    this.stateSignal.set('loading');
    try {
      this.listSignal.set(await this.api.list(true));
      this.stateSignal.set('ready');
    } catch {
      this.listSignal.set([]);
      this.stateSignal.set('failed');
    }
  }
}

function readPick(): string | null {
  return readStored(STORAGE_KEY, stringCodec, null);
}

/** Private mode: the pick lasts for this tab only. */
function writePick(value: string | null): void {
  writeStored(STORAGE_KEY, value, stringCodec, 'local', { removeWhen: (v) => !v });
}

/** A ticker with its exchange: GLD.US, BRK-B.US, BTC-USD.CC. */
const TICKER = /^[A-Z0-9^][A-Z0-9\-_&^]*\.[A-Z]{1,6}$/;

/**
 * The ticker a signal notification is about. Titles read "ETF trend: sell
 * some GLD.US" (the strategy's name, then the action), so the ticker is the
 * last word that looks like one. Older titles read "AAPL.US: entry signal".
 */
export function signalTicker(title: string): string | null {
  const words = title
    .toUpperCase()
    .split(/\s+/)
    .map((w) => w.replace(/[:,;.!?)]+$/, '').replace(/^\(+/, ''));
  for (let i = words.length - 1; i >= 0; i--) {
    if (TICKER.test(words[i])) return words[i];
  }
  return null;
}
