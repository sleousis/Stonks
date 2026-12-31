import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import {
  checkLiveOrders,
  chooseLiveStops,
  confirmLiveDowntime,
  demoteLiveStage,
  getAccountProfile,
  getBrokerGateways,
  getLiveAllocation,
  getLiveCapabilities,
  getLiveDowntime,
  getLiveGateReport,
  getLiveMargin,
  getLivePath,
  getLiveRecord,
  getLiveRules,
  listReconcileReports,
  getLiveStage,
  getLiveStops,
  getOptionDocuments,
  getOptionsLive,
  previewLiveOrders,
  promoteLiveStage,
  recordOptionDocument,
  setAccountProfile,
  setLiveAllocation,
  setOptionsApproval,
  startOptionRealRun,
  tickLivePathStep,
} from './generated/sdk.gen';
import type {
  AccountProfileBody,
  AccountProfileView,
  LiveAllocationUpdate,
  OptionsApprovalUpdate,
  RecordOptionDocument,
  StageDemoteBody,
  StagePromoteBody,
  StartRealRun,
  StopChoiceBody,
} from './models';

/**
 * A live portfolio's owner settings (the allocation and the account
 * profile), the live rules that act on it, its buying power and margin use, the broker gateways' health,
 * the reconciliation reports of your live portfolios, and the live stage
 * (roadmap 19.9): its gate report, promotion, demotion and the dry-run
 * preview. The settings writes and a promotion need a fresh second factor:
 * the session interceptor asks for a code when the API answers 403
 * `step_up_required`. A demotion and a preview do not.
 */
@Injectable({ providedIn: 'root' })
export class LiveService {
  allocation(portfolioId: string) {
    return unwrap(getLiveAllocation({ path: { portfolio_id: portfolioId } }));
  }

  setAllocation(portfolioId: string, body: LiveAllocationUpdate) {
    return unwrap(setLiveAllocation({ path: { portfolio_id: portfolioId }, body }));
  }

  /** The account profile, or null while none is set (the API answers 404). */
  async profile(portfolioId: string): Promise<AccountProfileView | null> {
    const result = await getAccountProfile({ path: { portfolio_id: portfolioId } });
    if (result.error !== undefined && result.response?.status === 404) return null;
    return unwrap(Promise.resolve(result));
  }

  setProfile(portfolioId: string, body: AccountProfileBody) {
    return unwrap(setAccountProfile({ path: { portfolio_id: portfolioId }, body }));
  }

  rules(portfolioId: string) {
    return unwrap(getLiveRules({ path: { portfolio_id: portfolioId } }));
  }

  /** Buying power and margin use, read from the broker now (roadmap 19.13). */
  margin(portfolioId: string) {
    return unwrap(getLiveMargin({ path: { portfolio_id: portfolioId } }));
  }

  /**
   * What the portfolio needs from its broker and whether the broker has
   * each, checked now (REQ-EXEC-BRK-18).
   */
  capabilities(portfolioId: string) {
    return unwrap(getLiveCapabilities({ path: { portfolio_id: portfolioId } }));
  }

  gateways() {
    return unwrap(getBrokerGateways());
  }

  /** The latest checks of your live portfolios against their brokers. */
  reconcileReports(limit = 10) {
    return unwrap(listReconcileReports({ query: { limit } })).then((page) => page.items);
  }

  stage(portfolioId: string, days = 20) {
    return unwrap(getLiveStage({ path: { portfolio_id: portfolioId }, query: { days } }));
  }

  /**
   * Have the exchange read one smallest buy of each order type and place
   * nothing (REQ-LEAD-COIN-18). The answer is the stage with the results.
   */
  checkOrders(portfolioId: string) {
    return unwrap(checkLiveOrders({ path: { portfolio_id: portfolioId }, body: {} }));
  }

  gateReport(portfolioId: string) {
    return unwrap(getLiveGateReport({ path: { portfolio_id: portfolioId } }));
  }

  /**
   * Every gate left between paper and live, in order, each with its state
   * and the one action that clears it (REQ-UX-MONEY-13). Checked now.
   */
  path(portfolioId: string) {
    return unwrap(getLivePath({ path: { portfolio_id: portfolioId } }));
  }

  /**
   * Tick (or untick) a step on the path that Stonks cannot see. Stored with
   * its date and never changed: a new tick adds a row (REQ-LEAD-START-2).
   */
  tickStep(portfolioId: string, step: string, done: boolean) {
    return unwrap(tickLivePathStep({ path: { portfolio_id: portfolioId, step }, body: { done } }));
  }

  /**
   * The real-money record: three returns per session, the test's range, the
   * gap, one phrase, proof so far, the frozen expectation and the events.
   */
  record(portfolioId: string) {
    return unwrap(getLiveRecord({ path: { portfolio_id: portfolioId } }));
  }

  promote(portfolioId: string, body: StagePromoteBody) {
    return unwrap(promoteLiveStage({ path: { portfolio_id: portfolioId }, body }));
  }

  demote(portfolioId: string, body: StageDemoteBody) {
    return unwrap(demoteLiveStage({ path: { portfolio_id: portfolioId }, body }));
  }

  /**
   * Whether protective stops are on or the risk is accepted, and every
   * real-money position with no confirmed stop (REQ-EXEC-DOWN-3).
   */
  stops(portfolioId: string) {
    return unwrap(getLiveStops({ path: { portfolio_id: portfolioId } }));
  }

  /** Stops on, or the risk accepted in writing. Needs a fresh second factor. */
  chooseStops(portfolioId: string, body: StopChoiceBody) {
    return unwrap(chooseLiveStops({ path: { portfolio_id: portfolioId }, body }));
  }

  /**
   * The times Stonks was off for a full trading day while this portfolio
   * traded real money, with what changed meanwhile (REQ-EXEC-DOWN-6).
   */
  downtime(portfolioId: string) {
    return unwrap(getLiveDowntime({ path: { portfolio_id: portfolioId } }));
  }

  /** The owner read what changed: new buys may go out again. */
  confirmDowntime(portfolioId: string, holdId: number) {
    return unwrap(confirmLiveDowntime({ path: { portfolio_id: portfolioId, hold_id: holdId } }));
  }

  /** Whether options may open here (off by default), and why not. */
  optionsLive(portfolioId: string) {
    return unwrap(getOptionsLive({ path: { portfolio_id: portfolioId } }));
  }

  /** The options approval level. Needs a fresh second factor. */
  setOptionsApproval(portfolioId: string, body: OptionsApprovalUpdate) {
    return unwrap(setOptionsApproval({ path: { portfolio_id: portfolioId }, body }));
  }

  /** Runs a tested options strategy with real money. Needs a fresh second factor. */
  startOptionRun(portfolioId: string, body: StartRealRun) {
    return unwrap(startOptionRealRun({ path: { portfolio_id: portfolioId }, body }));
  }

  /** What is known about key information documents for option buys. */
  optionDocuments(portfolioId: string) {
    return unwrap(getOptionDocuments({ path: { portfolio_id: portfolioId } }));
  }

  /** Records what you found about one underlying. Needs a fresh second factor. */
  recordOptionDocument(portfolioId: string, body: RecordOptionDocument) {
    return unwrap(recordOptionDocument({ path: { portfolio_id: portfolioId }, body }));
  }

  /** A dry run through the broker's what-if. It never sends an order. */
  preview(portfolioId: string) {
    return unwrap(previewLiveOrders({ path: { portfolio_id: portfolioId } }));
  }
}
