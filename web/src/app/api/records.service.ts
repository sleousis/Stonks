import { Injectable } from '@angular/core';

import { allItems, unwrap } from './api-call';
import {
  addRecordPublishCheck,
  answerRecordFlow,
  getRecordPublishing,
  listRecords,
  previewRecordFiles,
  publishRecord,
  setRecordPublishSwitch,
  setRecordTimestamps,
  withdrawRecord,
} from './generated/sdk/records.gen';
import type { PublishBody, PublishCheckBody } from './models';

/**
 * Sealed records of a portfolio and publishing one (docs/public-records.md).
 * Publishing needs the portfolio's owner and a fresh second factor: the
 * session interceptor asks for a code when the API answers 403
 * `step_up_required`.
 */
@Injectable({ providedIn: 'root' })
export class RecordsService {
  list(portfolioId: string) {
    return allItems((query) => unwrap(listRecords({ path: { portfolio_id: portfolioId }, query })));
  }

  setTimestamps(recordId: string, on: boolean) {
    return unwrap(setRecordTimestamps({ path: { record_id: recordId }, body: { on } }));
  }

  /** The exact files that would be public. Nothing leaves the server. */
  files(recordId: string, label: string) {
    return unwrap(previewRecordFiles({ path: { record_id: recordId }, query: { label } }));
  }

  publish(recordId: string, body: PublishBody) {
    return unwrap(publishRecord({ path: { record_id: recordId }, body }));
  }

  /** Say that a deposit on the broker's statement is not this portfolio's. */
  notMine(recordId: string, month: string, key: string) {
    return unwrap(answerRecordFlow({ path: { record_id: recordId }, body: { month, key } }));
  }

  withdraw(recordId: string) {
    return unwrap(withdrawRecord({ path: { record_id: recordId } }));
  }

  /** Whether this install may publish records, and what it waits for. */
  publishing() {
    return unwrap(getRecordPublishing());
  }

  addCheck(body: PublishCheckBody) {
    return unwrap(addRecordPublishCheck({ body }));
  }

  setSwitch(on: boolean) {
    return unwrap(setRecordPublishSwitch({ body: { on } }));
  }
}
