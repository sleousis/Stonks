import { Injectable } from '@angular/core';

import { allItems, unwrap } from './api-call';
import { SILENT_HEADERS } from '../core/http/interceptors';
import {
  approveUser,
  changeUserEmail,
  countPendingSignups,
  createUser,
  deleteUser,
  listUsers,
  resetUserMfa,
  resetUserPassword,
  setUserRealMoney,
  updateUser,
} from './generated/sdk.gen';
import type { UserCreateRequest, UserUpdateRequest, UserView } from './models';

/** A person as the New sign-ups view reads them (open sign-up, section 3). */
export type SignupUserView = UserView;

/**
 * People with an account (admins only). Identity, role and status, never
 * holdings. Changes need a fresh second factor; the session interceptor
 * asks for it when the API says so.
 */
@Injectable({ providedIn: 'root' })
export class UsersService {
  list() {
    return allItems((query) => unwrap(listUsers({ query })));
  }

  create(body: UserCreateRequest) {
    return unwrap(createUser({ body }));
  }

  update(userId: string, body: UserUpdateRequest) {
    return unwrap(updateUser({ path: { user_id: userId }, body }));
  }

  /** A person's new sign-in email (REQ-ACCT-ID-10); they are told in their feed. */
  changeEmail(userId: string, email: string) {
    return unwrap(changeUserEmail({ path: { user_id: userId }, body: { email } }));
  }

  resetMfa(userId: string) {
    return unwrap(resetUserMfa({ path: { user_id: userId } }));
  }

  /** Self-service accounts, for the New sign-ups view. */
  signups() {
    return allItems((query) => unwrap(listUsers({ query: { ...query, origin: 'self' } })));
  }

  /** How many accounts wait for an admin, for the nav count. Silent: a badge never toasts. */
  async pendingCount(): Promise<number> {
    const view = await unwrap(countPendingSignups({ headers: SILENT_HEADERS }));
    return view.count;
  }

  approve(userId: string) {
    return unwrap(approveUser({ path: { user_id: userId } }));
  }

  /** Removes a pending account; erases an active one (the same erasure as Delete my account). */
  remove(userId: string) {
    return unwrap(deleteUser({ path: { user_id: userId } }));
  }

  /** Allow or take back real money for one person, with a reason (REQ-ACCT-REG-20). */
  setRealMoney(userId: string, granted: boolean, reason: string) {
    return unwrap(setUserRealMoney({ path: { user_id: userId }, body: { granted, reason } }));
  }

  resetPassword(userId: string, newPassword: string) {
    return unwrap(
      resetUserPassword({ path: { user_id: userId }, body: { new_password: newPassword } }),
    );
  }
}
