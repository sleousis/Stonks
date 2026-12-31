import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  createPortfolio,
  getPortfolioCoins,
  getPortfolioIntraday,
  getPortfolioRiskLimits,
  getPortfolioTradingScope,
  handOverPortfolioCoin,
  listPortfolioShares,
  listPortfolios,
  renamePortfolio,
  setPortfolioCoins,
  setPortfolioIntraday,
  setPortfolioRiskLimits,
  setPortfolioStatus,
  setPortfolioTradingScope,
  sharePortfolio,
  turnOffPortfolioIntraday,
  unsharePortfolio,
} from './generated/sdk.gen';
import type {
  CoinHandover,
  IntradayPlan,
  IntradaySetupView,
  PortfolioCoinsUpdate,
  PortfolioCoinsView,
  PortfolioCreate,
  PortfolioLimitsView,
  PortfolioShareView,
  PortfolioStatusUpdate,
  PortfolioSummaryView,
  TradingScopeUpdate,
  TradingScopeView,
} from './models';

/**
 * One of the caller's portfolios (`GET /api/portfolios`): paper or live,
 * and which one reads use when no `portfolio_id` is sent.
 */
export type PortfolioRef = PortfolioSummaryView;

/** The caller's portfolios. A trader who only follows signals has none. */
@Injectable({ providedIn: 'root' })
export class PortfoliosService {
  /** Silent: pages show their own empty or error state. */
  list(): Promise<PortfolioRef[]> {
    return allItems((query) => unwrap(listPortfolios({ query, headers: SILENT_HEADERS })));
  }

  /** Open a new paper portfolio of the caller's (`POST /api/portfolios`). */
  create(body: PortfolioCreate): Promise<PortfolioRef> {
    return unwrap(createPortfolio({ body }));
  }

  /** Rename one of the caller's portfolios (404 when it isn't theirs). */
  rename(id: string, name: string): Promise<PortfolioRef> {
    return unwrap(renamePortfolio({ path: { portfolio_id: id }, body: { name } }));
  }

  /**
   * Pause, resume or archive one of the caller's portfolios, with a reason
   * for the audit log (REQ-ACCT-PF-5).
   */
  setStatus(
    id: string,
    status: PortfolioStatusUpdate['status'],
    reason: string,
  ): Promise<PortfolioRef> {
    return unwrap(setPortfolioStatus({ path: { portfolio_id: id }, body: { status, reason } }));
  }

  /** What a portfolio may open: asset classes and markets. Silent, the sheet shows a failure. */
  scope(id: string): Promise<TradingScopeView> {
    return unwrap(
      getPortfolioTradingScope({ path: { portfolio_id: id }, headers: SILENT_HEADERS }),
    );
  }

  setScope(id: string, body: TradingScopeUpdate): Promise<TradingScopeView> {
    return unwrap(setPortfolioTradingScope({ path: { portfolio_id: id }, body }));
  }

  /** What a portfolio does with coins: currency, fees, coins from outside. Silent, like `scope`. */
  coins(id: string): Promise<PortfolioCoinsView> {
    return unwrap(getPortfolioCoins({ path: { portfolio_id: id }, headers: SILENT_HEADERS }));
  }

  setCoins(id: string, body: PortfolioCoinsUpdate): Promise<PortfolioCoinsView> {
    return unwrap(setPortfolioCoins({ path: { portfolio_id: id }, body }));
  }

  /** Let the strategies sell a coin from outside, or take it back. */
  handOverCoin(id: string, body: CoinHandover): Promise<PortfolioCoinsView> {
    return unwrap(handOverPortfolioCoin({ path: { portfolio_id: id }, body }));
  }

  /** Trading during the day on a paper portfolio: what is set up, or why it cannot. Silent, like `scope`. */
  intraday(id: string): Promise<IntradaySetupView> {
    return unwrap(getPortfolioIntraday({ path: { portfolio_id: id }, headers: SILENT_HEADERS }));
  }

  /** Set it up, or change it, and turn it on from the next open. */
  setIntraday(id: string, body: IntradayPlan): Promise<IntradaySetupView> {
    return unwrap(setPortfolioIntraday({ path: { portfolio_id: id }, body }));
  }

  /** Off from the next open. The set-up stays. */
  async turnOffIntraday(id: string): Promise<void> {
    await unwrap(turnOffPortfolioIntraday({ path: { portfolio_id: id } }));
  }

  /** A portfolio's own risk limits, next to what it follows. Silent, like `scope`. */
  limits(id: string): Promise<PortfolioLimitsView> {
    return unwrap(getPortfolioRiskLimits({ path: { portfolio_id: id }, headers: SILENT_HEADERS }));
  }

  /** Replace a portfolio's own limits. They only ever tighten (REQ-ACCT-PF-6). */
  setLimits(
    id: string,
    limits: Record<string, unknown>,
    reason: string,
  ): Promise<PortfolioLimitsView> {
    return unwrap(setPortfolioRiskLimits({ path: { portfolio_id: id }, body: { limits, reason } }));
  }

  /** The people who may read a portfolio's order tickets. Silent, like `scope`. */
  shares(id: string): Promise<PortfolioShareView[]> {
    return allItems((query) =>
      unwrap(listPortfolioShares({ path: { portfolio_id: id }, query, headers: SILENT_HEADERS })),
    );
  }

  share(id: string, email: string): Promise<PortfolioShareView> {
    return unwrap(sharePortfolio({ path: { portfolio_id: id }, body: { email } }));
  }

  async unshare(id: string, shareId: string): Promise<void> {
    await unwrap(unsharePortfolio({ path: { portfolio_id: id, share_id: shareId } }));
  }
}
