import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  getLatestPrices,
  getLivePriceAccess,
  recordLivePriceAnswer,
} from './generated/sdk/live-prices.gen';
import type { LivePriceAnswerRequest } from './models';

/** The latest price of each ticker, and who may see live ones. */
@Injectable({ providedIn: 'root' })
export class LivePricesApi {
  /** Silent: a page keeps its closes when this fails. */
  latest(tickers: readonly string[]) {
    return unwrap(
      getLatestPrices({ query: { tickers: tickers.join(',') }, headers: SILENT_HEADERS }),
    );
  }

  /** Who sees the install's live prices (admins). */
  access() {
    return unwrap(getLivePriceAccess());
  }

  /** Write down what the data vendor answered (admins, second factor). */
  record(body: LivePriceAnswerRequest) {
    return unwrap(recordLivePriceAnswer({ body }));
  }
}
