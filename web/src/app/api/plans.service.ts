import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  actOnPlan,
  answerPlanDate,
  applyPlanDraft,
  catchUpPlanDate,
  changePlan,
  choosePlanMoney,
  createPlan,
  discardPlanDraft,
  getPlan,
  listPlanDates,
  listPlans,
  markPlanLine,
  previewPlan,
  rebalancePlan,
  replayPlan,
  replayStrategyPlan,
  setPlanWholeFund,
} from './generated/sdk.gen';
import type {
  PlanCreate,
  PlanLineMark,
  PlanMoneyChoice,
  PlanPreviewAsk,
  PlanReplayAsk,
  PlanTerms,
} from './models';

/** What a tap on a plan does: pause, resume, skip the next date or end. */
export type PlanAction = 'pause' | 'resume' | 'skip' | 'end';

/** What to do with a date whose money never reached the broker. */
export type MoneyChoice = NonNullable<PlanMoneyChoice['choice']>;

/** Your regular investing plans, their dates and the lists you mark. */
@Injectable({ providedIn: 'root' })
export class PlansService {
  list() {
    return allItems((query) => unwrap(listPlans({ query })));
  }

  get(id: string) {
    return unwrap(getPlan({ path: { plan_id: id } }));
  }

  /** What these terms would do. Saves nothing. The form shows a failure itself. */
  preview(body: PlanPreviewAsk) {
    return unwrap(previewPlan({ body, headers: SILENT_HEADERS }));
  }

  /** The form shows a refusal beside the fields, so it is not a toast too. */
  create(body: PlanCreate) {
    return unwrap(createPlan({ body, headers: SILENT_HEADERS }));
  }

  /** New terms from the next due date; the old version is kept. */
  change(id: string, body: PlanTerms) {
    return unwrap(changePlan({ path: { plan_id: id }, body, headers: SILENT_HEADERS }));
  }

  act(id: string, action: PlanAction) {
    return unwrap(actOnPlan({ path: { plan_id: id }, body: { action } }));
  }

  /** Every date of the plan, newest first, each with its list. */
  dates(id: string) {
    return allItems((query) => unwrap(listPlanDates({ path: { plan_id: id }, query })));
  }

  /** Your yes or no to a paper list that asked first. */
  answer(id: string, dueDate: string, yes: boolean) {
    return unwrap(answerPlanDate({ path: { plan_id: id, due_date: dueDate }, body: { yes } }));
  }

  /** Buy a missed date after all (once). */
  catchUp(id: string, dueDate: string) {
    return unwrap(catchUpPlanDate({ path: { plan_id: id, due_date: dueDate } }));
  }

  /** What a date missed for want of money does: skip it, buy with what is there, or wait. */
  chooseMoney(id: string, dueDate: string, choice: MoneyChoice) {
    return unwrap(choosePlanMoney({ path: { plan_id: id, due_date: dueDate }, body: { choice } }));
  }

  /** Your yes that one broad fund may be the whole plan, or its end. */
  wholeFund(id: string, ticker: string, yes: boolean) {
    return unwrap(setPlanWholeFund({ path: { plan_id: id }, body: { ticker, yes } }));
  }

  /** What you did with a line. The page shows a question about a split itself. */
  mark(id: string, dueDate: string, ticker: string, body: PlanLineMark) {
    return unwrap(
      markPlanLine({
        path: { plan_id: id, due_date: dueDate, ticker },
        body,
        headers: SILENT_HEADERS,
      }),
    );
  }

  /** The trades of a full rebalance, with cost and tax. Orders nothing. */
  rebalance(id: string) {
    return unwrap(rebalancePlan({ path: { plan_id: id } }));
  }

  /** The plan's terms over past prices, beside cash and a benchmark. */
  replay(id: string, query: { start?: string; end?: string; benchmark?: string }) {
    return unwrap(replayPlan({ path: { plan_id: id }, query }));
  }

  /** A plan on a followed strategy: a backtest of it with the plan's deposits. */
  replayStrategy(id: string, body: PlanReplayAsk) {
    return unwrap(replayStrategyPlan({ path: { plan_id: id }, body, headers: SILENT_HEADERS }));
  }

  /** Make a change that waited as a draft. */
  applyDraft(id: string, draftId: string) {
    return unwrap(applyPlanDraft({ path: { plan_id: id, draft_id: draftId } }));
  }

  discardDraft(id: string, draftId: string) {
    return unwrap(discardPlanDraft({ path: { plan_id: id, draft_id: draftId } }));
  }
}
