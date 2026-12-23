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
   * the list holds it already. With no list yet it starts one. Says which
   * list changed, so the button can tell the reader.
   */
  async toggleWatch(ticker: string): Promise<{ added: boolean; list: string }> {
    await this.load();
    const name = ticker.trim().toUpperCase();
    const list = this.target();
    if (!list) {
      const made = await this.api.create({ name: t(FIRST_LIST), tickers: [name] });
      this.listSignal.update((lists) => [...lists, made]);
      return { added: true, list: made.name };
    }
    const added = !list.tickers.includes(name);
    const tickers = added ? [...list.tickers, name] : list.tickers.filter((x) => x !== name);
    const saved = await this.api.update(list.id, { tickers });
    this.listSignal.update((lists) => lists.map((w) => (w.id === saved.id ? saved : w)));
    return { added, list: saved.name };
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
