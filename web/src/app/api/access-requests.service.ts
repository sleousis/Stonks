import { Injectable } from '@angular/core';

import { allItems, unwrap } from './api-call';
import {
  declineAccessRequest,
  listAccessRequests,
  requestTraderAccess,
} from './generated/sdk/people.gen';

/**
 * Asking for trader access, and answering those who asked (REQ-UX-ROLE-10).
 * Saying yes is a role change (`UsersService.update`), so it has no call here.
 */
@Injectable({ providedIn: 'root' })
export class AccessRequestsService {
  /** Ask the admins to make you a trader, once a week. */
  send() {
    return unwrap(requestTraderAccess());
  }

  /** Who waits for an answer, the oldest first (admins). */
  waiting() {
    return allItems((query) => unwrap(listAccessRequests({ query })));
  }

  /** Say no, with a reason the person reads in their profile (admins). */
  decline(requestId: number, reason: string) {
    return unwrap(declineAccessRequest({ path: { request_id: requestId }, body: { reason } }));
  }
}
