import { Injectable, computed, inject, signal } from '@angular/core';

import { type ConsentItem, type LegalKind, dueConsents } from '../../api/account.service';
import { AuthService } from '../../api/auth.service';
import type { AccessRequestView, MeView, MfaCodeRequest } from '../../api/models';
import { forgetKeptForm } from '../forms/kept-form';
import { ApiError } from '../http/api-error';
import { t } from '../i18n/translate';
import { ToastService } from '../notify/toast.service';
import { PrivateCachesService } from '../pwa/private-caches.service';
import { AuthTokenService } from './auth-token.service';
import { HARD_NAVIGATE, currentUrl } from './hard-navigate';
import { type Permission, allowed, denial, roleRequest } from './permissions';
import { SigningOut } from './signing-out';
import { PASSKEYS } from './webauthn';

/**
 * - `unknown`: not asked yet.
 * - `signed-in`: a session, an API token or the legacy token (`me` is set).
 * - `mfa-pending`: password accepted, the second factor is still missing.
 * - `open`: nobody signed in, but this API answers reads (dev profile).
 * - `signed-out`: sign in to continue.
 * - `unreachable`: the API did not answer (pages show their own errors).
 */
export type SessionStatus =
  'unknown' | 'signed-in' | 'mfa-pending' | 'open' | 'signed-out' | 'unreachable';

/** What the second-factor screen asks for: set up the app, or send a code. */
export type SecondFactorStep = 'enrol' | 'verify';

/**
 * The server's CSRF cookie: with the `__Host-` prefix over secure cookies
 * (the default), without it when `cookie_secure` is off (REQ-ACCT-SESS-10).
 */
const CSRF_COOKIES = ['__Host-stonks_csrf', 'stonks_csrf'] as const;

/**
 * Who is using the console, and the browser session's sign-in steps.
 *
 * The session itself is an HttpOnly cookie the console never sees. This
 * service keeps the CSRF token (from the sign-in responses, else the
 * readable CSRF cookie after a reload) for the session
 * interceptor, and the caller's identity from `GET /api/auth/me`. A browser
 * with neither that cookie nor an API token has nobody to ask about, so it
 * asks the public sign-up settings only whether reads are open here.
 * An API token saved in Settings (token mode) wins over the session, as it
 * does on the server.
 *
 * Signing out, or a different user turning up on the same tab, reloads the
 * page (`HARD_NAVIGATE`), so no root store keeps the last user's data (UX-07).
 */
@Injectable({ providedIn: 'root' })
export class SessionService {
  private readonly api = inject(AuthService);
  private readonly tokens = inject(AuthTokenService);
  private readonly hardNavigate = inject(HARD_NAVIGATE);
  private readonly privateCaches = inject(PrivateCachesService);
  private readonly passkeys = inject(PASSKEYS);
  private readonly toasts = inject(ToastService);
  private readonly signingOut = inject(SigningOut);

  private readonly meSignal = signal<MeView | null>(null);
  private readonly statusSignal = signal<SessionStatus>('unknown');
  private readonly stepSignal = signal<SecondFactorStep | null>(null);
  private readonly passkeyAtLogin = signal(false);
  private readonly deletionDueSignal = signal<string | null>(null);
  private readonly csrf = signal<string | null>(null);
  /** The notices this account still has to accept; null until asked. */
  private readonly consentDueSignal = signal<ConsentItem[] | null>(null);
  private loading: Promise<SessionStatus> | null = null;
  private consentLoading: Promise<ConsentItem[]> | null = null;
  /** The last user this tab showed, to notice a different one signing in. */
  private lastUserId: string | null = null;

  readonly me = this.meSignal.asReadonly();
  readonly status = this.statusSignal.asReadonly();
  /** The second-factor step the last sign-in (or 401) asked for, when known. */
  readonly step = this.stepSignal.asReadonly();
  /**
   * When the account whose password was just accepted will be deleted,
   * because its owner asked; else null. Finishing the sign-in keeps it.
   */
  readonly deletionDue = this.deletionDueSignal.asReadonly();
  /**
   * A passkey (or the phone's fingerprint or face) can finish this sign-in
   * or step-up: the account has one and this browser can use it.
   */
  readonly passkeyReady = computed(() => {
    if (!this.passkeys.supported()) return false;
    const me = this.meSignal();
    return me ? (me.passkeys ?? 0) > 0 : this.passkeyAtLogin();
  });
  /**
   * Terms, privacy or risk notices accepted at an older version (or never):
   * the consent step comes before anything else (open sign-up, 5.8).
   */
  readonly consentDue = this.consentDueSignal.asReadonly();
  private readonly consentDeclinedSignal = signal(false);
  /** They said not now to the notices: they may read, and a change asks again. */
  readonly consentDeclined = this.consentDeclinedSignal.asReadonly();

  readonly role = computed(() => this.meSignal()?.role ?? null);
  readonly isAdmin = computed(() => this.role() === 'admin');
  readonly canTrade = computed(() => this.role() === 'trader' || this.role() === 'admin');
  /** Signed in through the browser session (step-up works only here). */
  readonly viaSession = computed(() => this.meSignal()?.via === 'session');
  readonly signedIn = computed(() => this.statusSignal() === 'signed-in');
  /**
   * Signed in with the first password an admin set: the server opens
   * nothing until the person chooses their own (REQ-ACCT-AUTH-12).
   */
  readonly passwordChangeDue = computed(() => this.meSignal()?.password_change_due === true);
  /**
   * The API will answer reads: signed in, or open reads (dev profile).
   * App-wide pollers wait for this, so nothing asks a protected route
   * before sign-in, or before a first password is changed.
   */
  readonly canRead = computed(() => {
    const status = this.statusSignal();
    return (status === 'signed-in' && !this.passwordChangeDue()) || status === 'open';
  });

  /**
   * May the current user do this? Mirrors the server's policy (see
   * `permissions.ts`); use it to hide or disable actions. Reactive: reads
   * the `me` signal.
   */
  can(permission: Permission): boolean {
    return allowed(this.meSignal(), permission);
  }

  /** Why the current user may not do this (a short hint), or null. */
  whyNot(permission: Permission): string | null {
    return denial(this.meSignal(), permission);
  }

  /** The same, naming the role it needs and how to ask for it. */
  howToGet(permission: Permission): string | null {
    return roleRequest(this.meSignal(), permission);
  }

  /** The token for `X-CSRF-Token` on unsafe requests made with the session cookie. */
  csrfToken(): string | null {
    return this.csrf() ?? CSRF_COOKIES.map(readCookie).find((v) => v !== null) ?? null;
  }

  /** When the last "You do not have access to this" was let through, in ms. */
  private forbiddenShownAt = Number.NEGATIVE_INFINITY;
  private recheck: Promise<boolean> | null = null;

  /**
   * One "You do not have access to this" per burst (REQ-UX-ROLE-9): a page
   * that fires several calls after a role change says it once, not per call.
   */
  noteForbidden(now = Date.now()): boolean {
    if (now - this.forbiddenShownAt < FORBIDDEN_QUIET_MS) return false;
    this.forbiddenShownAt = now;
    return true;
  }

  /**
   * After a 403, ask who we are again (an admin may have changed the role),
   * once however many calls failed. True when the role changed: the nav and
   * every `can()` already follow the new one.
   */
  recheckAccess(): Promise<boolean> {
    this.recheck ??= (async () => {
      const before = this.role();
      await this.load(true);
      return this.role() !== before;
    })().finally(() => (this.recheck = null));
    return this.recheck;
  }

  /** Ask the API who we are, once; `force` asks again. */
  load(force = false): Promise<SessionStatus> {
    if (!force && this.statusSignal() !== 'unknown') return Promise.resolve(this.statusSignal());
    this.loading ??= this.fetch().finally(() => (this.loading = null));
    return this.loading;
  }

  /** Password step. Resolves to the second-factor step that comes next. */
  async login(email: string, password: string): Promise<SecondFactorStep> {
    const view = await this.api.login(email, password);
    this.csrf.set(view.csrf_token);
    this.meSignal.set(null);
    this.statusSignal.set('mfa-pending');
    this.stepSignal.set(view.next_step);
    this.passkeyAtLogin.set(!!view.passkey);
    this.deletionDueSignal.set(view.deletion_due_at ?? null);
    return view.next_step;
  }

  /**
   * What this account must accept before it may change anything. Asked
   * once per session; only a browser session can accept, so an API token
   * never sees the step. A failed call blocks nothing: the server still
   * refuses writes with `consent_required` and the interceptor routes here.
   */
  loadConsents(force = false): Promise<ConsentItem[]> {
    const me = this.meSignal();
    if (!me || me.via !== 'session') return Promise.resolve([]);
    // The server opens nothing before the first password is replaced
    // (REQ-ACCT-AUTH-12): ask after it, and remember nothing meanwhile.
    if (me.password_change_due) return Promise.resolve([]);
    if ((me as { consent_due?: boolean }).consent_due === false && !force) {
      this.consentDueSignal.set([]);
      return Promise.resolve([]);
    }
    const known = this.consentDueSignal();
    if (known && !force) return Promise.resolve(known);
    this.consentLoading ??= this.api
      .consents()
      .then(dueConsents)
      .catch(() => [] as ConsentItem[])
      .then((due) => {
        this.consentDueSignal.set(due);
        return due;
      })
      .finally(() => (this.consentLoading = null));
    return this.consentLoading;
  }

  /** Record the acceptance of these notices; resolves to what is still due. */
  async acceptConsents(kinds: LegalKind[]): Promise<ConsentItem[]> {
    const due = dueConsents(await this.api.acceptConsents(kinds));
    this.consentDueSignal.set(due);
    return due;
  }

  /** Read on without accepting. The server refuses every change meanwhile. */
  declineConsents(): void {
    this.consentDeclinedSignal.set(true);
  }

  /** The API refused a write with `consent_required`: ask again before the next page. */
  markConsentDue(): void {
    this.consentDueSignal.set(null);
    this.consentDeclinedSignal.set(false);
  }

  /** A new authenticator secret, while no second factor is set up. */
  startEnrolment() {
    return this.api.startEnrolment();
  }

  /** Confirm the authenticator. Finishes sign-in; returns the recovery codes (shown once). */
  async confirmEnrolment(code: string): Promise<string[]> {
    const res = await this.api.confirmEnrolment(code);
    if (res.csrf_token) this.csrf.set(res.csrf_token);
    await this.load(true);
    return res.recovery_codes ?? [];
  }

  /** Finish sign-in with a code, or refresh the step-up window when signed in. */
  async verify(body: MfaCodeRequest): Promise<void> {
    const res = await this.api.verify(body);
    await this.afterVerify(res.csrf_token, res.recovery_codes_left);
  }

  private async afterVerify(csrf: string | null | undefined, codesLeft: number): Promise<void> {
    if (csrf) this.csrf.set(csrf);
    if (this.statusSignal() === 'signed-in' && this.meSignal()) {
      this.meSignal.update((me) => (me ? { ...me, mfa_fresh: true } : me));
    } else {
      await this.load(true);
      this.warnFewCodes(codesLeft);
    }
  }

  /** After a sign-in, not a step-up: few recovery codes are left (REQ-ACCT-MFA-6). */
  private warnFewCodes(left: number): void {
    if (this.statusSignal() !== 'signed-in' || !(left <= FEW_CODES)) return;
    this.toasts.info(
      left === 0
        ? t('You have no recovery codes left. Without them, a lost phone locks you out.')
        : left === 1
          ? t('You have 1 recovery code left. Make new ones before you run out.')
          : t('You have {n} recovery codes left. Make new ones before you run out.', { n: left }),
      undefined,
      { label: t('Make new codes'), link: '/profile#security' },
    );
  }

  /** Replace the first password an admin set, then ask again who we are. */
  async changeFirstPassword(current: string, next: string): Promise<void> {
    await this.api.changeFirstPassword({ current_password: current, new_password: next });
    await this.load(true);
  }

  /** The API refused a call with `password_change_required`. */
  markPasswordChangeDue(): void {
    this.meSignal.update((me) => (me ? { ...me, password_change_due: true } : me));
  }

  /**
   * Ask the phone or security key, then the server. Finishes sign-in, or
   * refreshes the step-up window when signed in. Throws the browser's
   * refusal (cancelled, timed out) or the server's ApiError.
   */
  async verifyWithPasskey(): Promise<void> {
    const { options } = await this.api.passkeyOptions();
    const credential = await this.passkeys.get(options);
    const res = await this.api.verifyPasskey(credential);
    await this.afterVerify(res.csrf_token, res.recovery_codes_left);
  }

  /**
   * End the session, forget this tab's API token, and reload on the sign-in
   * page so nothing of this user stays in memory. Never throws. `to` is
   * where the reload lands (`/login?idle=1&next=...` after an idle sign-out).
   * The person's own sign-out also drops a form kept for them.
   */
  async logout(to = '/login'): Promise<void> {
    this.signingOut.start();
    try {
      await this.api.logout();
    } catch {
      // Already signed out on the server: nothing to undo.
    }
    if (to === '/login') forgetKeptForm();
    this.tokens.clear();
    this.csrf.set(null);
    this.markSignedOut();
    // Before the next page: nothing kept for reading offline is left for whoever signs in next.
    await this.privateCaches.clear();
    this.hardNavigate(to);
    this.signingOut.reloading();
  }

  /** The request for trader access this person just sent (REQ-UX-ROLE-10). */
  noteAccessRequest(request: AccessRequestView): void {
    this.meSignal.update((me) => (me ? { ...me, access_request: request } : me));
  }

  /** The API said the session is gone (expired, revoked). */
  markSignedOut(): void {
    this.meSignal.set(null);
    this.markConsentDue();
    this.stepSignal.set(null);
    this.statusSignal.set('signed-out');
    void this.privateCaches.clear();
  }

  /** The API said the second factor is still missing (and maybe which step). */
  markMfaPending(step: SecondFactorStep | null = null): void {
    this.meSignal.set(null);
    this.statusSignal.set('mfa-pending');
    if (step) this.stepSignal.set(step);
  }

  private async fetch(): Promise<SessionStatus> {
    let status: SessionStatus;
    try {
      // The server sets the CSRF cookie with the session cookie, for as long.
      if (!this.meSignal() && !this.tokens.hasToken() && !this.csrfToken()) {
        const { reads_open } = await this.api.visitorConfig();
        this.statusSignal.set(reads_open ? 'open' : 'signed-out');
        return this.statusSignal();
      }
      const me = await this.api.me();
      this.meSignal.set(me);
      this.stepSignal.set(null);
      status = 'signed-in';
      this.noticeUser(me.user_id);
    } catch (err) {
      const apiError = err instanceof ApiError ? err : null;
      if (apiError?.status === 401) {
        // Only the server saying "not signed in" forgets the user (UX-36).
        this.meSignal.set(null);
        if (apiError.code === 'mfa_required') {
          status = 'mfa-pending';
          if (apiError.nextStep) this.stepSignal.set(apiError.nextStep);
        } else if (apiError.code === 'reads_open') {
          // The server says in the 401 itself when reads need no credential.
          status = 'open';
        } else {
          status = 'signed-out';
          void this.privateCaches.clear();
        }
      } else if (this.meSignal()) {
        // A network blip or a server error: whoever was signed in still is.
        status = this.statusSignal();
      } else {
        status = apiError?.isNetwork ? 'unreachable' : 'signed-out';
      }
    }
    this.statusSignal.set(status);
    return status;
  }

  /** A different user on this tab than before: reload so no store keeps the old one. */
  private noticeUser(userId: string): void {
    const before = this.lastUserId;
    this.lastUserId = userId;
    if (before !== userId) this.markConsentDue();
    if (before !== null && before !== userId) {
      void this.privateCaches.clear().then(() => this.hardNavigate(currentUrl()));
    }
  }
}

/** Repeats of a 403 inside this window stay quiet (REQ-UX-ROLE-9). */
const FORBIDDEN_QUIET_MS = 10_000;

/** This many recovery codes or fewer: say so after each sign-in (REQ-ACCT-MFA-6). */
const FEW_CODES = 2;

function readCookie(name: string): string | null {
  try {
    for (const part of document.cookie.split(';')) {
      const [key, ...rest] = part.trim().split('=');
      if (key === name) return decodeURIComponent(rest.join('=')) || null;
    }
  } catch {
    // No document (tests, workers): no cookie.
  }
  return null;
}
