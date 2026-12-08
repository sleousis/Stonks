import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  getStreamStatus,
  listEngineBooks,
  listIntradaySnapshots,
  stopEngineBook,
} from './generated/sdk.gen';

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
}
