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
  acceptInvite,
  addPasskey,
  cancelMfaRecovery,
  changePassword,
  checkAuth,
  confirmAlertEmail,
  confirmEmail,
  confirmMfaEnrolment,
  confirmMfaRecovery,
  createApiToken,
  endOtherAccess,
  forgotPassword,
  getContact,
  getLegalDocument,
  getMe,
  getMfaRecovery,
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
  requestMfaRecovery,
  requestMfaRecoveryByResetLink,
  resendSignupLink,
  resetPasswordByLink,
  revokeApiToken,
  setMyFormat,
  setMyLanguage,
  setMyTimezone,
  signOutOtherSessions,
  signOutSession,
  signUp,
  startMfaEnrolment,
  startPasskeyRegistration,
  startPasskeyVerification,
  updateMe,
  verifyMfa,
  verifyPasskey,
} from './generated/sdk/auth.gen';
import type { LanguageRequest } from './generated/types.gen';
import type {
  AccessEndRequest,
  MfaCodeRequest,
  PasswordChangeRequest,
  SignupConfigView,
  TokenCreateRequest,
} from './models';

/** How long the first page may reuse what the starting console just read. */
const KEEP_CONFIG_MS = 10_000;

/**
 * Sign-in, second factor, the caller's identity and their API tokens
 * (`/api/auth/*`). Sign-in calls are silent: the login screens explain
 * failures themselves.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private keptConfig: { config: Promise<SignupConfigView>; at: number } | null = null;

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
  setLanguage(language: string | null) {
    // The API answers which ones it keeps; the browser keeps any.
    const body = { language } as LanguageRequest;
    return unwrap(setMyLanguage({ body, headers: SILENT_HEADERS }));
  }

  /** Keep your region format for figures and dates on the account (REQ-QUAL-I18N-4). */
  setFormat(numberLocale: string | null) {
    return unwrap(setMyFormat({ body: { number_locale: numberLocale } }));
  }

  /** Keep your time zone on the account (REQ-ACCT-ID-9). */
  setTimezone(timezone: string) {
    return unwrap(setMyTimezone({ body: { timezone } }));
  }

  /** Give an account with no time zone yet this device's. Silent: nobody asked for it. */
  fillInTimezone(timezone: string) {
    return unwrap(
      setMyTimezone({ body: { timezone, only_if_unset: true }, headers: SILENT_HEADERS }),
    );
  }

  /** Your own display name (REQ-ACCT-ID-10). */
  updateMe(displayName: string) {
    return unwrap(updateMe({ body: { display_name: displayName } }));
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

  /** The same at the first sign-in, where the screen explains a refusal itself. Silent. */
  changeFirstPassword(body: PasswordChangeRequest) {
    return unwrap(changePassword({ body, headers: SILENT_HEADERS }));
  }

  /** Choose a first password with an invite link's token (REQ-UX-HELP-8). Silent. */
  acceptInvite(token: string, password: string) {
    return unwrap(acceptInvite({ body: { token, password }, headers: SILENT_HEADERS }));
  }

  /** Revoke every API token of yours, unlink Telegram, or both (REQ-ACCT-AUTH-11). */
  endOtherAccess(body: AccessEndRequest) {
    return unwrap(endOtherAccess({ body }));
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
    const kept = this.keptConfig;
    this.keptConfig = null;
    if (kept && Date.now() - kept.at < KEEP_CONFIG_MS) return kept.config;
    return unwrap(getSignupConfig({ headers: SILENT_HEADERS }));
  }

  /**
   * The same for a console that starts with nobody signed in: it only needs
   * to know whether reads are open. The first page that opens (landing,
   * sign-in, sign-up) reads the same settings, so it gets this answer.
   */
  visitorConfig() {
    this.keptConfig = null;
    const config = this.signupConfig();
    const kept = { config, at: Date.now() };
    this.keptConfig = kept;
    // A start without a connection asks again every few seconds: a failure
    // kept for the next question would answer it, and the one after, for good.
    config.catch(() => {
      if (this.keptConfig === kept) this.keptConfig = null;
    });
    return config;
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

  /**
   * An account with a second factor also sends a code or a recovery code
   * (REQ-ACCT-REG-8); without one the answer is `second_factor_required`.
   */
  resetPassword(token: string, password: string, factor: MfaCodeRequest = {}) {
    return unwrapWithRetry(
      resetPasswordByLink({ body: { token, password, ...factor }, headers: SILENT_HEADERS }),
    );
  }

  /** From the code screen: mail a link that confirms a lost second factor reset. */
  requestMfaRecovery() {
    return unwrap(requestMfaRecovery({ headers: SILENT_HEADERS }));
  }

  /** The same from the reset page, for a person who lost the password too. */
  requestMfaRecoveryByResetLink(token: string) {
    return unwrapWithRetry(
      requestMfaRecoveryByResetLink({ body: { token }, headers: SILENT_HEADERS }),
    );
  }

  /** Spends the link; answers when the reset takes effect. */
  confirmMfaRecovery(token: string) {
    return unwrapWithRetry(confirmMfaRecovery({ body: { token }, headers: SILENT_HEADERS }));
  }

  /** A waiting reset of the caller's second factor (`due_at` null when none). */
  mfaRecovery() {
    return unwrap(getMfaRecovery({ headers: SILENT_HEADERS }));
  }

  cancelMfaRecovery() {
    return unwrap(cancelMfaRecovery({ headers: SILENT_HEADERS }));
  }

  /** Spends the link mailed to a new alert address (REQ-NOTIF-MAIL-8). */
  confirmAlertEmail(token: string) {
    return unwrapWithRetry(confirmAlertEmail({ body: { token }, headers: SILENT_HEADERS }));
  }

  legal(kind: LegalKind): Promise<LegalText> {
    return unwrap(getLegalDocument({ path: { kind }, headers: SILENT_HEADERS }));
  }

  /** The contact address an admin set, or null (REQ-QUAL-COMP-7). */
  contact() {
    return unwrap(getContact({ headers: SILENT_HEADERS }));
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
