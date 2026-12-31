import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  Injector,
  type OnInit,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import type { ConsentItem, LegalKind } from '../../api/account.service';
import { AuthService } from '../../api/auth.service';
import type { EnrolStartView } from '../../api/models';
import { OnboardingService } from '../../api/onboarding.service';
import { safeNext } from '../../core/auth/auth.guards';
import { AuthTokenService } from '../../core/auth/auth-token.service';
import { WrongCodes } from '../../core/auth/clock-hint';
import { PASSWORD_MAX, PASSWORD_MIN, passwordPolicy } from '../../core/auth/passwords';
import { SessionService } from '../../core/auth/session.service';
import { passkeyErrorText } from '../../core/auth/webauthn';
import { FormKeeperService } from '../../core/forms/form-keeper.service';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { formatDate } from '../../core/format/format';
import { LanguageSwitch } from '../../core/i18n/language-switch';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import {
  NotificationPermissionService,
  type NotificationState,
  OTHER_WAYS,
  type PushStatus,
} from '../../core/pwa/notification-permission.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { BrandLockup, BrandMark } from '../../shared/ui/brand-mark';
import { CopyButton } from '../../shared/ui/copy-button';
import { OneTimeSecret } from '../../shared/ui/one-time-secret';
import { LegalSheet } from '../legal/legal-sheet';
import { AccountNotReady, type NotReadyCode, isNotReady } from '../signup/account-not-ready';
import {
  COPY,
  LEGAL_NAMES,
  consentLead,
  deletionDay,
  documentList,
  fieldCodes,
  fieldMessage,
  problemCode,
} from '../signup/signup-copy';
import { SignupState } from '../signup/signup-state';
import { QrCode } from './qr-code';

/**
 * - `loading`: a reload mid sign-in, until the next step is known (UX-70).
 * - `password`: email and password (an API token sits under "For scripts").
 * - `keep`: the owner asked to delete this account; signing in keeps it, so ask (REQ-UX-STATE-5).
 * - `enrol`: first login, set up the authenticator app from a QR code.
 * - `verify`: a code from the app, or a recovery code.
 * - `codes`: the ten recovery codes, shown once.
 * - `new-password`: replace the first password an admin set, before anything else opens.
 * - `push`: offer alerts on this device, once, to someone whose setup guide is done. A new
 *   person goes to the guide instead, which asks after they follow a strategy.
 * - `consent`: accept the Terms, Privacy or Risk notice that changed (open sign-up, 5.8).
 */
export type LoginStep =
  | 'loading'
  | 'password'
  | 'keep'
  | 'enrol'
  | 'verify'
  | 'codes'
  | 'new-password'
  | 'push'
  | 'consent';

const HEADINGS: Record<LoginStep, string> = {
  loading: msg('Signing in'),
  password: msg('Sign in'),
  keep: COPY.P5.title,
  enrol: msg('Set up your authenticator app'),
  verify: msg('Enter your code'),
  codes: msg('Save your recovery codes'),
  'new-password': msg('Choose your own password'),
  push: msg('Get alerts on this device?'),
  consent: msg('Before you continue'),
};

/** The step each screen belongs to, shown over the heading. */
const FLOW_STEP: Record<LoginStep, 1 | 2 | 3 | null> = {
  loading: null,
  password: 1,
  keep: 2,
  enrol: 2,
  verify: 2,
  codes: 3,
  'new-password': 3,
  push: 3,
  consent: 3,
};

/**
 * Sign-in: password, then the second factor (set up at first login), then
 * recovery codes and the push offer after a first login. Shown without the
 * app frame (`data.bare`).
 */
@Component({
  selector: 'app-login-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ReactiveFormsModule,
    RouterLink,
    QrCode,
    OneTimeSecret,
    CopyButton,
    BrandMark,
    BrandLockup,
    AccountNotReady,
    LegalSheet,
    TranslatePipe,
    LanguageSwitch,
  ],
  templateUrl: './login.page.html',
  styleUrl: './login.page.scss',
})
export class LoginPage implements OnInit {
  private readonly session = inject(SessionService);
  private readonly authApi = inject(AuthService);
  private readonly signupState = inject(SignupState);
  private readonly onboarding = inject(OnboardingService);
  private readonly tokens = inject(AuthTokenService);
  private readonly router = inject(Router);
  private readonly fb = inject(NonNullableFormBuilder);
  private readonly injector = inject(Injector);
  private readonly headingEl = viewChild.required<ElementRef<HTMLElement>>('headingRef');
  protected readonly push = inject(NotificationPermissionService);
  /** A half-filled form waits for this person (REQ-ACCT-SESS-13). */
  protected readonly keptForm = inject(FormKeeperService).pending;

  /** `?step=code`: the password is done, ask for the second factor. */
  readonly step = input<string>();
  /** `?next=/path`: where to go afterwards. */
  readonly next = input<string>();
  /** `?idle=1`: the console signed out after the idle limit (REQ-UX-A11Y-9). */
  readonly idle = input<string>();
  /** `?confirmed=1`: straight from Confirm my email. */
  readonly confirmed = input<string>();

  protected readonly current = signal<LoginStep>('password');
  protected readonly heading = computed(() => t(HEADINGS[this.current()]));
  /**
   * Where the sign-in stands, for the steps over the heading: 1 for the
   * password, 2 for the code (setting up the app or entering it), 3 once
   * both are done (recovery codes, alerts). Null while loading.
   */
  protected readonly flowStep = computed(() => FLOW_STEP[this.current()]);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);

  /** "Your account will be deleted on 2026-12-21. Keep it?" */
  protected readonly deletionLead = computed(() => {
    const due = this.session.deletionDue();
    return due ? deletionDay(formatDate(due)) : '';
  });

  protected readonly enrolment = signal<EnrolStartView | null>(null);
  protected readonly recoveryCodes = signal<string[]>([]);
  protected readonly savedCodes = signal(false);
  protected readonly useRecovery = signal(false);
  /** The lost second factor link was mailed. */
  protected readonly recoverySent = signal(false);
  /**
   * The API-token form is for scripts and local work: folded away under
   * "For scripts", open only when this server runs with open reads (dev).
   */
  protected readonly tokenPathOpen = computed(() => this.session.status() === 'open');
  /** Under Sign in, and added to the error after two wrong tries (FR-19). */
  protected readonly copy = COPY;
  private failedTries = 0;
  /** App codes refused in a row, for the clock hint (REQ-ACCT-MFA-11). */
  private readonly wrongCodes = new WrongCodes();
  /**
   * A correct password on an account that cannot sign in yet: the email is
   * not confirmed, or an admin has not approved it (open sign-up, 5.2).
   */
  protected readonly notReady = signal<{ code: NotReadyCode; email: string } | null>(null);

  /** The sign-up mode, for the line under the ticket. A failed call shows the link. */
  private readonly signupConfig = resource({ loader: () => this.authApi.signupConfig() });
  protected readonly signupClosed = computed(
    () => (this.signupConfig.hasValue() ? this.signupConfig.value() : null)?.mode === 'closed',
  );

  // Consent step -----------------------------------------------------------------
  protected readonly due = signal<ConsentItem[]>([]);
  protected readonly accepted = signal<ReadonlySet<LegalKind>>(new Set());
  protected readonly reading = signal<LegalKind | null>(null);
  protected readonly legalNames = LEGAL_NAMES;
  protected readonly consentLead = computed(() =>
    consentLead(documentList(this.due().map((d) => d.kind)), this.due().length),
  );
  protected readonly allAccepted = computed(
    () => this.due().length > 0 && this.due().every((d) => this.accepted().has(d.kind)),
  );
  /** Why alerts did not turn on, after the trader asked (UX-46). */
  protected readonly pushProblem = signal<string | null>(null);

  protected readonly passwordForm = this.fb.group({
    // Back from "Email confirmed": the address typed on the sign-up form, if this tab has it.
    email: [this.signupState.email() ?? '', [Validators.required, Validators.maxLength(320)]],
    password: ['', [Validators.required, Validators.maxLength(1024)]],
  });
  protected readonly codeForm = this.fb.group({
    code: ['', [Validators.required, Validators.maxLength(64)]],
  });
  protected readonly newPasswordForm = this.fb.group({
    current: ['', [Validators.required, Validators.maxLength(1024)]],
    next: ['', [Validators.required, passwordPolicy(PASSWORD_MIN, PASSWORD_MAX)]],
  });
  protected readonly showNew = signal(false);
  /** What the server said about the new password, until it is edited. */
  private readonly newRefused = signal<string | null>(null);
  protected readonly tokenForm = this.fb.group({
    token: ['', [Validators.required, Validators.maxLength(512)]],
  });

  /** The secret in groups of four, for typing into the app by hand. */
  protected readonly groupedSecret = computed(
    () =>
      this.enrolment()
        ?.secret.match(/.{1,4}/g)
        ?.join(' ') ?? '',
  );

  constructor() {
    // The consent guard and the interceptor send people here mid-session.
    effect(() => {
      if (this.step() === 'consent') untracked(() => void this.startConsent());
      if (this.step() === 'new-password') untracked(() => void this.startNewPassword());
    });
    this.newPasswordForm.controls.next.valueChanges.subscribe(() => this.newRefused.set(null));
  }

  ngOnInit(): void {
    if (this.step() === 'consent' || this.step() === 'new-password') {
      this.current.set('loading');
      return;
    }
    const known = this.session.step();
    if (this.step() === 'code' || known) {
      // The landing page took the password of an account its owner asked to delete.
      if (known && this.session.deletionDue()) {
        this.current.set('keep');
        return;
      }
      // Mid sign-in: show a short wait, not the password form, until the step is known.
      this.current.set('loading');
      void this.startSecondFactor(known);
    }
  }

  protected async signIn(): Promise<void> {
    if (this.passwordForm.invalid) {
      this.passwordForm.markAllAsTouched();
      return;
    }
    const { email, password } = this.passwordForm.getRawValue();
    this.notReady.set(null);
    await this.run(async () => {
      try {
        const next = await this.session.login(email.trim(), password);
        this.failedTries = 0;
        this.passwordForm.controls.password.reset();
        if (this.session.deletionDue()) this.go('keep');
        else await this.startSecondFactor(next);
      } catch (err) {
        const code = problemCode(err);
        if (isNotReady(code)) {
          this.passwordForm.controls.password.reset();
          this.notReady.set({ code, email: email.trim() });
          return;
        }
        // A lost connection is not a wrong password: no "Forgot" hint for it.
        if (err instanceof ApiError && err.isNetwork) throw err;
        // Nor are too many tries: the minutes to wait are the one thing to read (REQ-UX-SEC-4).
        if (err instanceof ApiError && err.code === 'too_many_attempts') throw err;
        this.failedTries += 1;
        if (this.failedTries < 2) throw err;
        throw new Error(`${errorMessage(err)} ${t(FORGOT)}`, { cause: err });
      }
    });
  }

  protected async confirmEnrolment(): Promise<void> {
    if (this.codeForm.invalid) {
      this.codeForm.markAllAsTouched();
      return;
    }
    await this.run(async () => {
      const codes = await this.withClockHint(() => this.session.confirmEnrolment(this.code()));
      this.codeForm.reset();
      this.recoveryCodes.set(codes);
      if (codes.length) this.go('codes');
      else await this.continueAfterCodes();
    });
  }

  protected async verify(): Promise<void> {
    if (this.codeForm.invalid) {
      this.codeForm.markAllAsTouched();
      return;
    }
    const value = this.code();
    await this.run(async () => {
      if (this.useRecovery()) await this.session.verify({ recovery_code: value });
      else await this.withClockHint(() => this.session.verify({ code: value }));
      this.codeForm.reset();
      await this.finish();
    });
  }

  /** Send an app code; from the third wrong one in a row the error names the phone's clock. */
  private async withClockHint<T>(send: () => Promise<T>): Promise<T> {
    try {
      const result = await send();
      this.wrongCodes.reset();
      return result;
    } catch (err) {
      throw new Error(this.wrongCodes.message(err), { cause: err });
    }
  }

  /** The phone's fingerprint or face, or a security key (REQ-UX-PHONE-11). */
  protected readonly passkeyReady = this.session.passkeyReady;

  protected async usePasskey(): Promise<void> {
    await this.run(async () => {
      try {
        await this.session.verifyWithPasskey();
      } catch (err) {
        const plain = passkeyErrorText(err);
        throw plain ? new Error(plain, { cause: err }) : err;
      }
      this.codeForm.reset();
      await this.finish();
    });
  }

  /**
   * Lost the app and the recovery codes (REQ-ACCT-REG-15): mail a link
   * that confirms a reset. The reset waits (72 hours by default), and any
   * signed-in session can cancel it.
   */
  protected async requestRecovery(): Promise<void> {
    await this.run(async () => {
      await this.authApi.requestMfaRecovery();
      this.recoverySent.set(true);
    });
  }

  protected toggleRecovery(): void {
    this.useRecovery.update((v) => !v);
    this.codeForm.reset();
    this.error.set(null);
  }

  /** Keep the account: finish the sign-in, which is what keeps it. */
  protected async keepAccount(): Promise<void> {
    await this.run(() => this.startSecondFactor(this.session.step()));
  }

  /**
   * The codes are saved. The first password an admin set is replaced first.
   * Then a new person goes straight to the setup guide: it has them follow a
   * strategy, then asks about alerts, so the browser asks once there is
   * something to send (REQ-UX-PHONE-13). Anyone else gets the offer here.
   */
  protected async afterCodes(): Promise<void> {
    await this.run(() => this.continueAfterCodes());
  }

  /** {@link afterCodes} for a step already inside `run`, which would refuse a second one. */
  private async continueAfterCodes(): Promise<void> {
    if (this.session.passwordChangeDue()) {
      this.go('new-password');
      return;
    }
    if (await this.guideWaits()) await this.router.navigateByUrl('/welcome');
    else this.offerPush();
  }

  /** The guide has steps left, and the person was not heading anywhere else. */
  private async guideWaits(): Promise<boolean> {
    if (safeNext(this.next()) !== '/') return false;
    try {
      return (await this.onboarding.get()).show;
    } catch {
      return false;
    }
  }

  private offerPush(): void {
    const state = this.push.state();
    if (state === 'unsupported' || state === 'denied' || state === 'granted') {
      void this.finish();
    } else {
      this.go('push');
    }
  }

  /** Continue only once alerts are really on; otherwise say why (UX-46). */
  protected async enablePush(): Promise<void> {
    this.pushProblem.set(null);
    await this.push.enable();
    if (this.push.push() === 'on') {
      await this.finish();
      return;
    }
    this.pushProblem.set(
      this.push.error()
        ? `${t('Alerts did not turn on.')} ${t(LATER)}`
        : pushProblemText(this.push.state(), this.push.push()),
    );
  }

  protected skipPush(): void {
    void this.finish();
  }

  /** Token mode (local dev, scripts): save the token for this tab and check it. */
  protected async useToken(): Promise<void> {
    if (this.tokenForm.invalid) {
      this.tokenForm.markAllAsTouched();
      return;
    }
    await this.run(async () => {
      this.tokens.setToken(this.tokenForm.controls.token.value);
      const status = await this.session.load(true);
      if (status !== 'signed-in') {
        this.tokens.clear();
        throw new Error(t('That token did not work. Check it and try again.'));
      }
      this.tokenForm.reset();
      await this.finish();
    });
  }

  /** Sent here by a guard or the API: the first password still stands. */
  private async startNewPassword(): Promise<void> {
    this.current.set('loading');
    const status = await this.session.load();
    if (status !== 'signed-in') this.go('password');
    else await this.finish();
  }

  protected newPasswordError(): string | null {
    const refused = this.newRefused();
    if (refused) return refused;
    const c = this.newPasswordForm.controls.next;
    if (!c.touched || c.valid) return null;
    return t(c.getError('password') === 'too_long' ? COPY.D7.long : COPY.D7.short);
  }

  protected async changeFirstPassword(): Promise<void> {
    if (this.newPasswordForm.invalid) {
      this.newPasswordForm.markAllAsTouched();
      return;
    }
    const { current, next } = this.newPasswordForm.getRawValue();
    await this.run(async () => {
      try {
        await this.session.changeFirstPassword(current, next);
      } catch (err) {
        const words = fieldMessage(fieldCodes(err)['password'] ?? '');
        if (words) {
          this.newRefused.set(words);
          return;
        }
        if (problemCode(err) === 'invalid_credentials') {
          throw new Error(t('The password you were given did not match. Type it again.'), {
            cause: err,
          });
        }
        throw err;
      }
      this.newPasswordForm.reset();
      // A first sign-in goes on to the alerts offer, a later one to the page.
      if (this.recoveryCodes().length) await this.continueAfterCodes();
      else await this.finish();
    });
  }

  /** Show the notices that changed, or carry on when nothing is due. */
  private async startConsent(): Promise<void> {
    this.current.set('loading');
    const status = await this.session.load();
    if (status !== 'signed-in') {
      this.go('password');
      return;
    }
    const due = await this.session.loadConsents(true);
    if (!due.length) {
      await this.finish();
      return;
    }
    this.due.set(due);
    this.accepted.set(new Set());
    this.go('consent');
  }

  protected toggleAccept(kind: LegalKind, on: boolean): void {
    this.accepted.update((set) => {
      const next = new Set(set);
      if (on) next.add(kind);
      else next.delete(kind);
      return next;
    });
  }

  protected openNotice(kind: LegalKind, event: Event): void {
    event.preventDefault();
    this.reading.set(kind);
  }

  /** No to the notices: read only, with the way to delete the account (REQ-ACCT-REG-6). */
  protected lookAround(to?: string): void {
    this.session.declineConsents();
    void this.router.navigateByUrl(to ?? safeNext(this.next()));
  }

  protected async acceptConsents(): Promise<void> {
    if (!this.allAccepted()) return;
    await this.run(async () => {
      const left = await this.session.acceptConsents(this.due().map((d) => d.kind));
      if (left.length) {
        this.due.set(left);
        this.accepted.set(new Set());
        return;
      }
      await this.finish();
    });
  }

  protected async signOut(): Promise<void> {
    await this.session.logout();
  }

  protected startOver(): void {
    this.codeForm.reset();
    this.enrolment.set(null);
    this.go('password');
  }

  /**
   * Enrol or verify. When we don't know which (a reload mid sign-in), asking
   * for a new secret answers it: that only works while no app is set up.
   */
  private async startSecondFactor(known: 'enrol' | 'verify' | null): Promise<void> {
    if (known === 'verify') {
      this.go('verify');
      return;
    }
    try {
      this.enrolment.set(await this.session.startEnrolment());
      this.go('enrol');
    } catch (err) {
      if (known === 'enrol') {
        this.go('password');
        this.error.set(errorMessage(err));
      } else {
        this.go('verify');
      }
    }
  }

  private code(): string {
    return this.codeForm.controls.code.value.replace(/\s+/g, '');
  }

  private go(step: LoginStep): void {
    this.error.set(null);
    if (this.current() === step) return;
    this.current.set(step);
    // Screen readers and keyboards land on the new step's heading.
    afterNextRender(() => this.headingEl().nativeElement.focus(), { injector: this.injector });
  }

  private async finish(): Promise<void> {
    if (this.session.passwordChangeDue()) {
      this.go('new-password');
      return;
    }
    await this.router.navigateByUrl(safeNext(this.next()));
  }

  private async run(action: () => Promise<void>): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      await action();
    } catch (err) {
      this.error.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}

const LATER = msg('You can turn them on later in Notifications, Alert settings.');
const FORGOT = msg('Forgot your password? Use the link below to reset it.');

/** Why alerts are still off after the trader asked for them, in one line. */
function pushProblemText(state: NotificationState, push: PushStatus): string {
  if (state === 'denied')
    return `${t('Alerts are blocked for this site in your browser.')} ${t(OTHER_WAYS)}`;
  if (push === 'waiting-for-server') {
    return `${t('This server cannot send alerts yet. Ask your admin.')} ${t(LATER)}`;
  }
  if (push === 'no-worker') {
    return `${t('Alerts need the installed app or a secure connection.')} ${t(LATER)}`;
  }
  if (state === 'unsupported') return `${t('This browser cannot show alerts.')} ${t(LATER)}`;
  return `${t('Your browser did not allow alerts.')} ${t(LATER)}`;
}
