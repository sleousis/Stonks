import { Injectable } from '@angular/core';

import { MONEY_WRITE_HEADERS } from '../core/http/interceptors';

import { allItems, unwrap } from './api-call';
import {
  listBooksHistory,
  listCashFlows,
  recordCashFlow,
  reverseCashFlow,
} from './generated/sdk/portfolio.gen';
import type { CashFlowCreate } from './generated/types.gen';

/**
 * Deposits and withdrawals of one of your portfolios. Returns are time and
 * money weighted from them, so a deposit never shows as profit. Recording
 * one moves a simulated book's cash.
 */
@Injectable({ providedIn: 'root' })
export class CashFlowsService {
  list(portfolioId: string) {
    return allItems((query) =>
      unwrap(listCashFlows({ path: { portfolio_id: portfolioId }, query })),
    );
  }

  // The page shows the message itself (REQ-BOOKS-ST-5). An unknown result is a toast too.
  record(portfolioId: string, body: CashFlowCreate) {
    return unwrap(
      recordCashFlow({ path: { portfolio_id: portfolioId }, body, headers: MONEY_WRITE_HEADERS }),
    );
  }

  /** Correct a flow recorded by mistake: a linked entry of today takes it back. */
  reverse(portfolioId: string, flowId: number, note: string | null) {
    return unwrap(
      reverseCashFlow({
        path: { portfolio_id: portfolioId, flow_id: flowId },
        body: { note },
        headers: MONEY_WRITE_HEADERS,
      }),
    );
  }

  /** Every change to the portfolio's books, newest first, one page at a time. */
  history(portfolioId: string, query: { limit: number; offset: number }) {
    return unwrap(listBooksHistory({ path: { portfolio_id: portfolioId }, query }));
  }
}
