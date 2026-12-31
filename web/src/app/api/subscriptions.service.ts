import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  getFollowNotes,
  listSubscriptions,
  moveSubscription,
  subscribe,
  updateSubscription,
} from './generated/sdk.gen';
import type {
  FollowNotes,
  SubscribeRequest,
  SubscriptionMove,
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
 *   POST  /api/subscriptions/{id}/move <- { to }
 *         to the newer version its `newer_version` shows (409 when it moved on)
 */

export type { SubscribeRequest, SubscriptionUpdate, SubscriptionView };
export type SubscriptionMode = SubscriptionView['mode'];

@Injectable({ providedIn: 'root' })
export class SubscriptionsService {
  list(): Promise<SubscriptionView[]> {
    return allItems((query) => unwrap(listSubscriptions({ query })));
  }

  /** What each of your portfolios does differently with a rule strategy, and what it has off. */
  notes(strategyId: string): Promise<FollowNotes> {
    const query = { strategy_id: strategyId };
    return unwrap(getFollowNotes({ query, headers: SILENT_HEADERS }));
  }

  /** `silent`: the caller says a refusal in its own words (no interceptor toast). */
  subscribe(body: SubscribeRequest, silent = false): Promise<SubscriptionView> {
    return unwrap(subscribe({ body, ...(silent ? { headers: SILENT_HEADERS } : {}) }));
  }

  update(id: string, body: SubscriptionUpdate): Promise<SubscriptionView> {
    return unwrap(updateSubscription({ path: { subscription_id: id }, body }));
  }

  /** Move a follow to the newer version of its strategy (REQ-LEAD-LIB-7). */
  move(id: string, to: string): Promise<SubscriptionMove> {
    return unwrap(moveSubscription({ path: { subscription_id: id }, body: { to } }));
  }
}
