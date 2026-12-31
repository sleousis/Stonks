import { Injectable } from '@angular/core';

import { allItems, unwrap } from './api-call';
import { SILENT_HEADERS } from '../core/http/interceptors';
import {
  listPeopleNeedingAttention,
  openPerson,
  resendPersonConfirmation,
  sendPersonTestNotification,
  signOutPerson,
  unlockPerson,
} from './generated/sdk/people.gen';

/**
 * The people portal (REQ-ACCT-PPL, admins only): what keeps Stonks from
 * working for a person, and the fixes. Never holdings, amounts or secrets.
 * Opening a person is written to the audit log by the API.
 */
@Injectable({ providedIn: 'root' })
export class PeopleService {
  /** Who has something to fix. Silent: the people list stands without it. */
  attention() {
    return allItems((query) =>
      unwrap(listPeopleNeedingAttention({ query, headers: SILENT_HEADERS })),
    );
  }

  open(userId: string) {
    return unwrap(openPerson({ path: { user_id: userId } }));
  }

  signOut(userId: string) {
    return unwrap(signOutPerson({ path: { user_id: userId } }));
  }

  unlock(userId: string) {
    return unwrap(unlockPerson({ path: { user_id: userId } }));
  }

  resendConfirmation(userId: string) {
    return unwrap(resendPersonConfirmation({ path: { user_id: userId } }));
  }

  sendTest(userId: string) {
    return unwrap(sendPersonTestNotification({ path: { user_id: userId } }));
  }
}
