import { Injectable, InjectionToken, inject, signal } from '@angular/core';

import { MarketService } from '../../api/market.service';
import { SessionService } from '../../core/auth/session.service';

/**
 * Whether tickers carry their instrument's name and a Watch button. The app
 * turns it on (app.config.ts). It is off by default, so a component built on
 * its own does not ask the API for names and lists.
 */
export const TICKER_HELP = new InjectionToken<boolean>('TICKER_HELP', {
  providedIn: 'root',
  factory: () => false,
});

/** The most tickers the API names in one read. */
const BATCH = 100;

/**
 * What people call a ticker (REQ-UX-COPY-9): "Apple Inc" for AAPL.US. Every
 * ticker a view shows asks here, and the ones asked in the same moment go
 * out as one read. A name is asked once per visit. A name that cannot be
 * read stays empty: the ticker is still there, and nothing waits for it.
 */
@Injectable({ providedIn: 'root' })
export class InstrumentNamesService {
  private readonly api = inject(MarketService);
  private readonly session = inject(SessionService);
  private readonly on = inject(TICKER_HELP);
  private readonly names = signal<ReadonlyMap<string, string>>(new Map());
  private readonly asked = new Set<string>();
  private waiting: string[] = [];

  /** The name, or null while it is not known. Reactive. */
  name(ticker: string): string | null {
    return this.names().get(ticker) ?? null;
  }

  /** Have `ticker` named, if it was not asked before. */
  ask(ticker: string): void {
    if (!this.on || !ticker || this.asked.has(ticker) || !this.session.canRead()) return;
    this.asked.add(ticker);
    this.waiting.push(ticker);
    if (this.waiting.length === 1) queueMicrotask(() => this.send());
  }

  private send(): void {
    const tickers = this.waiting;
    this.waiting = [];
    for (let i = 0; i < tickers.length; i += BATCH) void this.read(tickers.slice(i, i + BATCH));
  }

  private async read(tickers: string[]): Promise<void> {
    try {
      const { names } = await this.api.names(tickers);
      this.names.update((known) => new Map([...known, ...Object.entries(names)]));
    } catch {
      // Asked again the next time a view shows it.
      for (const ticker of tickers) this.asked.delete(ticker);
    }
  }
}
