import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { checkBuyable } from './generated/sdk/plans.gen';

/** What to check: a list of tickers, or everything one strategy can choose. */
export interface BuyableAsk {
  tickers?: readonly string[];
  strategyId?: string;
  /** The portfolio whose account rules answer (the server picks one without it). */
  portfolioId?: string | null;
}

/** May you buy it with real money? One check for every place you pick (REQ-LEAD-COST-5). */
@Injectable({ providedIn: 'root' })
export class BuyableService {
  check(ask: BuyableAsk) {
    return unwrap(
      checkBuyable({
        query: {
          ...(ask.strategyId
            ? { strategy_id: ask.strategyId }
            : { tickers: [...(ask.tickers ?? [])] }),
          ...(ask.portfolioId ? { portfolio_id: ask.portfolioId } : {}),
        },
        headers: SILENT_HEADERS,
      }),
    );
  }
}
