import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import {
  answerRetirementChoice,
  listRetirementChoices,
} from './generated/sdk/retirement-choices.gen';
import type { RetirementChoiceView } from './models';

/*
 * What to do with a retired strategy's positions (REQ-STRAT-XA-2).
 *
 *   GET   /api/retirement-choices                    -> your open questions (a page)
 *   POST  /api/retirement-choices/{id}/answer        <- { choice: exit | keep }
 *         exit sells them at the next run, keep holds them. Answered once.
 */

export type { RetirementChoiceView };
export type RetirementChoice = 'exit' | 'keep';

@Injectable({ providedIn: 'root' })
export class RetirementChoicesService {
  list(): Promise<RetirementChoiceView[]> {
    return unwrap(listRetirementChoices({ query: { limit: 100 } })).then((page) => page.items);
  }

  answer(id: string, choice: RetirementChoice): Promise<RetirementChoiceView> {
    return unwrap(answerRetirementChoice({ path: { choice_id: id }, body: { choice } }));
  }
}
