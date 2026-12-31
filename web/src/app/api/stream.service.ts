import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { listIntradaySnapshots } from './generated/sdk/risk.gen';
import { getStreamStatus } from './generated/sdk/features.gen';
import {
  getEngineControl,
  listEngineBooks,
  listEngineHistory,
  startEngine,
  stopEngine,
  stopEngineBook,
} from './generated/sdk/stream.gen';

/** The live intraday engine: stream health, latency and the silent-engine alarm. */
@Injectable({ providedIn: 'root' })
export class StreamService {
  status() {
    return unwrap(getStreamStatus());
  }

  /**
   * The latest intraday P&L row of one portfolio (the whole book, its
   * latest day). No id: the caller's default portfolio.
   */
  async latestPnl(portfolioId?: string) {
    const page = await unwrap(
      listIntradaySnapshots({
        query: { limit: 1, ...(portfolioId ? { portfolio_id: portfolioId } : {}) },
      }),
    );
    return page.items[0] ?? null;
  }

  /**
   * The intraday engine books on the caller's portfolios (an admin sees
   * every book). Silent: the card shows its own error state.
   */
  engineBooks() {
    return unwrap(listEngineBooks({ headers: SILENT_HEADERS }));
  }

  /** Stop one engine book: Stop trading on its portfolio, with a reason. */
  stopEngineBook(bookId: string, reason: string) {
    return unwrap(stopEngineBook({ path: { book_id: bookId }, body: { reason } }));
  }

  /** The engine for an admin: on or off, running, its latest run, the crash limit. */
  engineControl() {
    return unwrap(getEngineControl({ headers: SILENT_HEADERS }));
  }

  /** Start the engine for today's session, with a reason (admins). */
  startEngine(reason: string) {
    return unwrap(startEngine({ body: { reason } }));
  }

  /** Ask the running engine to stop, with a reason (admins). */
  stopEngine(reason: string) {
    return unwrap(stopEngine({ body: { reason } }));
  }

  /** The engine history, newest first. `beforeId`: older rows. */
  engineHistory(beforeId?: number) {
    return unwrap(
      listEngineHistory({
        query: { limit: 50, ...(beforeId ? { before_id: beforeId } : {}) },
        headers: SILENT_HEADERS,
      }),
    );
  }
}
