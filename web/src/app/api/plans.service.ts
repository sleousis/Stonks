import { Injectable } from '@angular/core';

import { allItems, unwrap } from './api-call';
import {
  actOnPlan,
  catchUpPlanDate,
  changePlan,
  createPlan,
  getPlan,
  listPlanDates,
  listPlans,
  markPlanLine,
} from './generated/sdk.gen';
import type { PlanCreate, PlanLineMark, PlanTerms } from './models';

/** What a tap on a plan does: pause, resume, skip the next date or end. */
export type PlanAction = 'pause' | 'resume' | 'skip' | 'end';

/** Your regular investing plans, their dates and the lists you mark. */
@Injectable({ providedIn: 'root' })
export class PlansService {
  list() {
    return allItems((query) => unwrap(listPlans({ query })));
  }

  get(id: string) {
    return unwrap(getPlan({ path: { plan_id: id } }));
  }

  create(body: PlanCreate) {
    return unwrap(createPlan({ body }));
  }

  /** New terms from the next due date; the old version is kept. */
  change(id: string, body: PlanTerms) {
    return unwrap(changePlan({ path: { plan_id: id }, body }));
  }

  act(id: string, action: PlanAction) {
    return unwrap(actOnPlan({ path: { plan_id: id }, body: { action } }));
  }

  /** Every date of the plan, newest first, each with its list. */
  dates(id: string) {
    return allItems((query) => unwrap(listPlanDates({ path: { plan_id: id }, query })));
  }

  /** Buy a missed date after all (once). */
  catchUp(id: string, dueDate: string) {
    return unwrap(catchUpPlanDate({ path: { plan_id: id, due_date: dueDate } }));
  }

  mark(id: string, dueDate: string, ticker: string, body: PlanLineMark) {
    return unwrap(markPlanLine({ path: { plan_id: id, due_date: dueDate, ticker }, body }));
  }
}
