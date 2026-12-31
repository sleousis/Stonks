import { Injectable, inject } from '@angular/core';

import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';

import { SILENT_HEADERS } from '../core/http/interceptors';

import { unwrap } from './api-call';
import { getOrderSync, listFills, listOrders } from './generated/sdk/orders.gen';
import type { ListFillsData, ListOrdersData } from './models';

/** Orders placed by ticks and their fills, for the picked portfolio. */
@Injectable({ providedIn: 'root' })
export class OrdersService {
  private readonly ctx = inject(PortfolioContextService);

  list(query?: ListOrdersData['query']) {
    return unwrap(listOrders({ query: { ...this.ctx.query(), ...query } }));
  }

  /**
   * When Stonks last read the portfolio's broker and the orders whose state
   * there is not known (REQ-EXEC-ORD-13). Silent: the list stands without it.
   */
  sync() {
    return unwrap(getOrderSync({ query: this.ctx.query(), headers: SILENT_HEADERS }));
  }

  fills(query?: ListFillsData['query']) {
    return unwrap(listFills({ query: { ...this.ctx.query(), ...query } }));
  }
}
