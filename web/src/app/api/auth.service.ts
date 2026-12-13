import { Injectable, inject } from '@angular/core';

import { AuthTokenService } from '../core/auth/auth-token.service';
import { SILENT_HEADERS } from '../core/http/interceptors';
import {
  type LegalKind,
  type LegalText,
  type SignupRequest,
  unwrapWithRetry,
} from './account.service';
import { allItems, unwrap } from './api-call';
import {
  acceptConsents,
  addPasskey,
  changePassword,
  checkAuth,
  confirmEmail,
  confirmMfaEnrolment,
  createApiToken,
  forgotPassword,
  getLegalDocument,
  getMe,
  getSignupConfig,
  listApiTokenUses,
  listApiTokens,
  listConsents,
  listMcpToolsets,
  listPasskeys,
  listSessions,
  login,
  logout,
  regenerateRecoveryCodes,
  removePasskey,
  resendSignupLink,
  resetPasswordByLink,
  revokeApiToken,
  setMyLanguage,
  signOutOtherSessions,
  signOutSession,
  signUp,
  startMfaEnrolment,
  startPasskeyRegistration,
  startPasskeyVerification,
  verifyMfa,
  verifyPasskey,
} from './generated/sdk.gen';
import type { MfaCodeRequest, PasswordChangeRequest, TokenCreateRequest } from './models';

/**
 * Sign-in, second factor, the caller's identity and their API tokens
 * (`/api/auth/*`). Sign-in calls are silent: the login screens explain
 * failures themselves.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly auth = inject(AuthTokenService);

  /**
   * `GET /api/auth/check` with the saved token, even when reads normally go
   * without it: 200 means accepted, 401 rejected, 503 "the API has no token
   * configured". Silent: Settings explains the outcome itself.
   */
  check() {
    return unwrap(checkAuth({ headers: this.withToken() }));
  }

  /** Who the credential (API token, else the session cookie) belongs to. Silent. */
  me() {
    return unwrap(getMe({ headers: this.withToken() }));
  }

  login(email: string, password: string) {
    return unwrap(login({ body: { email, password }, headers: SILENT_HEADERS }));
  }

  startEnrolment() {
    return unwrap(startMfaEnrolment({ headers: SILENT_HEADERS }));
  }

  confirmEnrolment(code: string) {
    return unwrap(confirmMfaEnrolment({ body: { code }, headers: SILENT_HEADERS }));
  }

  /** A TOTP code or a recovery code: finishes sign-in, or refreshes the step-up window. */
  verify(body: MfaCodeRequest) {
    return unwrap(verifyMfa({ body, headers: SILENT_HEADERS }));
  }

  /**
   * Keep the console language on the account (REQ-QUAL-I18N-9); null goes
   * back to the browser's. Silent: the switch has already happened here.
   */
  setLanguage(language: 'en' | 'el' | null) {
    return unwrap(setMyLanguage({ body: { language }, headers: SILENT_HEADERS }));
  }

  logout() {
    return unwrap(logout({ headers: SILENT_HEADERS }));
  }

  // Passkeys and phone biometrics (REQ-ACCT-MFA-9) --------------------------

  /** Options for `navigator.credentials.get`: sign-in or step-up. Silent. */
  passkeyOptions() {
    return unwrap(startPasskeyVerification({ headers: SILENT_HEADERS }));
  }

  /** The browser's answer: finishes sign-in, or refreshes the step-up window. Silent. */
  verifyPasskey(credential: Record<string, unknown>) {
    return unwrap(verifyPasskey({ body: { credential }, headers: SILENT_HEADERS }));
  }

  passkeys() {
    return allItems((query) => unwrap(listPasskeys({ query })));
  }

  /** Options for `navigator.credentials.create` (needs a fresh second factor). */
  startPasskeyRegistration() {
    return unwrap(startPasskeyRegistration());
  }

  addPasskey(name: string, credential: Record<string, unknown>) {
    return unwrap(addPasskey({ body: { name, credential } }));
  }

  removePasskey(passkeyId: string) {
    return unwrap(removePasskey({ path: { passkey_id: passkeyId } }));
  }

  changePassword(body: PasswordChangeRequest) {
    return unwrap(changePassword({ body }));
  }

  regenerateRecoveryCodes() {
    return unwrap(regenerateRecoveryCodes());
  }

  tokens() {
    return allItems((query) => unwrap(listApiTokens({ query })));
  }

  createToken(body: TokenCreateRequest) {
    return unwrap(createApiToken({ body }));
  }

  /** The MCP tool groups a token can be limited to. */
  toolsets() {
    return allItems((query) => unwrap(listMcpToolsets({ query })));
  }

  revokeToken(tokenId: string) {
    return unwrap(revokeApiToken({ path: { token_id: tokenId } }));
  }

  /** The last 20 uses of one of your tokens, newest first (REQ-API-AUTH-20). */
  tokenUses(tokenId: string) {
    return allItems((query) => unwrap(listApiTokenUses({ path: { token_id: tokenId }, query })));
  }

  // Signed-in devices (REQ-UX-SEC-3) -------------------------------------

  /** Your signed-in sessions, the most recently used first; `current` is this one. */
  sessions() {
    return allItems((query) => unwrap(listSessions({ query })));
  }

  /** Signs out one of your sessions. */
  signOutSession(sessionId: string) {
    return unwrap(signOutSession({ path: { session_id: sessionId } }));
  }

  /** Signs out every session but this one; answers how many. */
  signOutOthers() {
    return unwrap(signOutOtherSessions());
  }

  // Open sign-up (docs/design/open-signup.md, 8.5) ------------------------
  // Public routes, all silent: the sign-up and password pages say what
  // went wrong in their own words. Rate limits keep their Retry-After.

  /** Mode, email availability, captcha, legal versions and password limits. */
  signupConfig() {
    return unwrap(getSignupConfig({ headers: SILENT_HEADERS }));
  }

  signUp(body: SignupRequest) {
    return unwrapWithRetry(signUp({ body, headers: SILENT_HEADERS }));
  }

  /** Spends the link's token. It came in the URL fragment, so no server log saw it. */
  confirmEmail(token: string) {
    return unwrapWithRetry(confirmEmail({ body: { token }, headers: SILENT_HEADERS }));
  }

  /** Always answers the same, whether or not the email has an account. */
  resend(email: string) {
    return unwrapWithRetry(resendSignupLink({ body: { email }, headers: SILENT_HEADERS }));
  }

  forgotPassword(email: string) {
    return unwrapWithRetry(forgotPassword({ body: { email }, headers: SILENT_HEADERS }));
  }

  resetPassword(token: string, password: string) {
    return unwrapWithRetry(
      resetPasswordByLink({ body: { token, password }, headers: SILENT_HEADERS }),
    );
  }

  legal(kind: LegalKind): Promise<LegalText> {
    return unwrap(getLegalDocument({ path: { kind }, headers: SILENT_HEADERS }));
  }

  /** Every notice with this account's acceptance; `due` marks what is still to accept. */
  consents() {
    return unwrap(listConsents({ headers: SILENT_HEADERS }));
  }

  acceptConsents(kinds: LegalKind[]) {
    return unwrap(acceptConsents({ body: { kinds }, headers: SILENT_HEADERS }));
  }

  private withToken(): Record<string, string> {
    const token = this.auth.token();
    return token ? { ...SILENT_HEADERS, Authorization: `Bearer ${token}` } : { ...SILENT_HEADERS };
  }
}
