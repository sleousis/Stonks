import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  getFollowNotes,
  listSubscriptions,
  subscribe,
  updateSubscription,
} from './generated/sdk.gen';
import type {
  PortfolioNotes,
  SubscribeRequest,
  SubscriptionUpdate,
  SubscriptionView,
} from './models';

/*
 * The trader's strategy subscriptions (design: accounts-and-modes.md,
 * section 4), through the generated SDK.
 *
 *   GET   /api/subscriptions        -> the caller's own, paged
 *   POST  /api/subscriptions        <- { strategy_id, mode notify|paper, portfolio_id? }
 *         auto is never a starting mode (409)
 *   PATCH /api/subscriptions/{id}   <- { enabled?, mode?, reason? }
 *         mode 'auto' needs a fresh second factor (403 step_up_required)
 *         and passes the auto gate (409 with the blockers otherwise).
 */

export type { SubscribeRequest, SubscriptionUpdate, SubscriptionView };
export type SubscriptionMode = SubscriptionView['mode'];

@Injectable({ providedIn: 'root' })
export class SubscriptionsService {
  list(): Promise<SubscriptionView[]> {
    return allItems((query) => unwrap(listSubscriptions({ query })));
  }

  /** What each of your portfolios does differently with a rule strategy. */
  async notes(strategyId: string): Promise<PortfolioNotes[]> {
    const query = { strategy_id: strategyId };
    return (await unwrap(getFollowNotes({ query, headers: SILENT_HEADERS }))).portfolios;
  }

  /** `silent`: the caller says a refusal in its own words (no interceptor toast). */
  subscribe(body: SubscribeRequest, silent = false): Promise<SubscriptionView> {
    return unwrap(subscribe({ body, ...(silent ? { headers: SILENT_HEADERS } : {}) }));
  }

  update(id: string, body: SubscriptionUpdate): Promise<SubscriptionView> {
    return unwrap(updateSubscription({ path: { subscription_id: id }, body }));
  }
}
