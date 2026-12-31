import { Injectable, inject } from '@angular/core';

import { MONEY_WRITE_HEADERS, SILENT_HEADERS } from '../core/http/interceptors';
import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';

import { unwrap } from './api-call';
import {
  cancelOrder,
  changeManualOrder,
  grantOrderOverride,
  placeManualOrder,
  planManualOrder,
  previewManualOrder,
} from './generated/sdk/orders.gen';
import type {
  ManualOrderChange,
  ManualOrderRequest,
  OrderCancelRequest,
  OrderOverrideRequest,
  TradePlanRequest,
} from './generated/types.gen';

/**
 * Manual orders on the picked portfolio: preview (every check, nothing
 * placed), place, change (cancel and replace) and cancel. A real-money book
 * answers 403 `step_up_required` until the second factor is fresh. A refused
 * order is 409 `order_refused` with the risk rules' adjustments.
 *
 * Preview, place and change are silent: the order ticket shows every failure
 * inline next to the order, with the rules' adjustments, so no toast repeats
 * it. Only a place or change whose result is not known is a toast too. Cancel
 * toasts its failure like any other action.
 */
@Injectable({ providedIn: 'root' })
export class ManualOrdersService {
  private readonly ctx = inject(PortfolioContextService);

  preview(body: ManualOrderRequest) {
    return unwrap(previewManualOrder({ body: this.withPortfolio(body), headers: SILENT_HEADERS }));
  }

  /** A whole-share size from the chosen risk and the stop. Nothing is placed. */
  plan(body: TradePlanRequest) {
    return unwrap(planManualOrder({ body: this.withPortfolio(body), headers: SILENT_HEADERS }));
  }

  place(body: ManualOrderRequest) {
    return unwrap(
      placeManualOrder({ body: this.withPortfolio(body), headers: MONEY_WRITE_HEADERS }),
    );
  }

  change(clientId: string, body: ManualOrderChange) {
    return unwrap(
      changeManualOrder({
        path: { client_id: clientId },
        body: this.withPortfolio(body),
        headers: MONEY_WRITE_HEADERS,
      }),
    );
  }

  /**
   * Let one blocked order through once (REQ-PORT-PRE-11): admins with a
   * fresh second factor. The named rule sits out that order only.
   */
  grantOverride(body: OrderOverrideRequest) {
    return unwrap(grantOrderOverride({ body, headers: SILENT_HEADERS }));
  }

  cancel(clientId: string, body: OrderCancelRequest) {
    return unwrap(cancelOrder({ path: { client_id: clientId }, body: this.withPortfolio(body) }));
  }

  private withPortfolio<T extends { portfolio_id?: string | null }>(body: T): T {
    return { portfolio_id: this.ctx.query().portfolio_id ?? null, ...body };
  }
}
