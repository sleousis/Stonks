import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import {
  type AbstractControl,
  NonNullableFormBuilder,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { BusyButton } from '../../shared/ui/busy-button';
import { anyEmail } from '../../core/auth/email';

import type { LegalKind } from '../../api/account.service';
import { AuthService } from '../../api/auth.service';
import { activeFormat, zoneName } from '../../core/format/format';
import { PASSWORD_MAX, PASSWORD_MIN, passwordPolicy } from '../../core/auth/passwords';
import { LegalSheet } from '../legal/legal-sheet';
import { CaptchaWidget } from './captcha-widget';
import { PublicSheet } from './public-sheet';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { COPY, fieldCodes, fieldMessage, formMessage, problemCode } from './signup-copy';
import { SignupState } from './signup-state';

type Field = 'email' | 'display_name' | 'password' | 'accept';
const ORDER: readonly Field[] = ['email', 'display_name', 'password', 'accept'];
const IDS: Record<Field, string> = {
  email: 'su-email',
  display_name: 'su-name',
  password: 'su-password',
  accept: 'su-accept',
};
/** The server names the terms and the risk notice apart; the form has one box for both. */
const FIELD_OF_SERVER: Readonly<Record<string, Field | 'captcha_token'>> = {
  email: 'email',
  display_name: 'display_name',
  password: 'password',
  accept_terms: 'accept',
  accept_risk: 'accept',
  captcha_token: 'captcha_token',
};

/**
 * Create account (`/signup`, section 5.3): one screen, so the whole cost
 * shows up front. The server's `status` decides where the person goes
 * next (check your email, or wait for an admin), never anything the email
 * says. Shown without the app frame.
 */
@Component({
  selector: 'app-signup-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ReactiveFormsModule,
    RouterLink,
    PublicSheet,
    LegalSheet,
    CaptchaWidget,
    TranslatePipe,
  ],
  templateUrl: './signup.page.html',
  styleUrl: './signup.page.scss',
})
export class SignupPage {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly state = inject(SignupState);
  private readonly fb = inject(NonNullableFormBuilder);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  protected readonly copy = COPY;
  protected readonly closedTitle = msg('Sign-up is closed');
  protected readonly ids = IDS;

  protected readonly config = resource({ loader: () => this.auth.signupConfig() });
  /** The config, or null while loading or after a failed call. */
  private readonly cfg = computed(() => (this.config.hasValue() ? this.config.value() : null));
  /** Closed: the form is replaced by D4. A failed config call still shows the form. */
  protected readonly closed = computed(() => this.cfg()?.mode === 'closed');
  protected readonly ready = computed(() => !this.config.isLoading());
  protected readonly captcha = computed(() => {
    const c = this.cfg()?.captcha;
    return c && c.provider !== 'none' && c.site_key ? c : null;
  });
  private readonly limits = computed(
    () => this.cfg()?.password ?? { min: PASSWORD_MIN, max: PASSWORD_MAX },
  );

  protected readonly form = this.fb.group({
    email: [this.state.email() ?? '', [Validators.required, anyEmail, Validators.maxLength(320)]],
    display_name: [
      this.state.name() ?? '',
      [Validators.required, Validators.maxLength(80), notBlank],
    ],
    password: ['', [Validators.required, passwordPolicy(PASSWORD_MIN, PASSWORD_MAX)]],
    /** The terms, the privacy notice and the risk notice, in one box (REQ-ACCT-REG-6). */
    accept: [false, Validators.requiredTrue],
    /** The honeypot: hidden from people and screen readers, left empty by them. */
    website: [''],
  });

  /** This device's zone, kept on the new account (REQ-ACCT-ID-9). */
  protected readonly zone = activeFormat().timeZone;
  protected readonly zoneText = zoneName();

  protected readonly showPassword = signal(false);
  protected readonly busy = signal(false);
  protected readonly formError = signal<string | null>(null);
  /** Field errors the server sent, until that field changes. */
  protected readonly serverErrors = signal<Partial<Record<Field | 'captcha_token', string>>>({});
  protected readonly captchaToken = signal<string | null>(null);
  protected readonly captchaReset = signal(0);
  protected readonly reading = signal<LegalKind | null>(null);

  constructor() {
    for (const name of ORDER) {
      (this.form.controls[name] as AbstractControl).valueChanges.subscribe(() =>
        this.clearServer(name),
      );
    }
  }

  /** The error under a field, or null: the server's words first, then the form's. */
  protected error(name: Field): string | null {
    const server = this.serverErrors()[name];
    if (server) return server;
    const c = this.form.controls[name];
    if (!c.touched || c.valid) return null;
    switch (name) {
      case 'email':
        return t(COPY.D5);
      case 'display_name':
        return c.hasError('maxlength')
          ? t('Use at most {n} characters.', { n: 80 })
          : t('Enter your name.');
      case 'password': {
        const problem = c.getError('password');
        if (problem === 'too_long') {
          return t('Use at most {n} characters.', { n: this.limits().max });
        }
        return t('Use at least {n} characters.', { n: this.limits().min });
      }
      default:
        return t(COPY.D10);
    }
  }

  protected describedBy(name: Field, hint?: string): string | null {
    const ids = [hint, this.error(name) ? `${IDS[name]}-error` : null].filter(Boolean);
    return ids.length ? ids.join(' ') : null;
  }

  /**
   * A press on Create account leaves the last field in focus. Else that field
   * shows its error between press and release, the button moves away from
   * under the pointer and the press is lost.
   */
  protected holdStill(event: Event): void {
    if ((event.target as Element).closest('button[type="submit"]')) event.preventDefault();
  }

  protected async submit(): Promise<void> {
    if (this.busy()) return;
    this.formError.set(null);
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      this.focusFirstError();
      return;
    }
    if (this.captcha() && !this.captchaToken()) {
      this.serverErrors.update((e) => ({ ...e, captcha_token: COPY.D11 }));
      return;
    }
    const v = this.form.getRawValue();
    const email = v.email.trim();
    const name = v.display_name.trim();
    this.busy.set(true);
    try {
      const answer = await this.auth.signUp({
        email,
        display_name: name,
        password: v.password,
        accept_terms: v.accept,
        accept_risk: v.accept,
        website: v.website,
        captcha_token: this.captchaToken(),
        timezone: this.zone,
      });
      this.state.remember(email, name);
      this.state.emailAvailable.set(this.cfg()?.email_available ?? null);
      this.form.controls.password.reset();
      await this.router.navigate(
        answer.status === 'awaiting_approval' ? ['/signup/waiting'] : ['/signup/sent'],
      );
    } catch (err) {
      this.showProblem(err);
    } finally {
      this.busy.set(false);
    }
  }

  protected open(kind: LegalKind, event: Event): void {
    event.preventDefault();
    this.reading.set(kind);
  }

  protected onCaptcha(token: string | null): void {
    this.captchaToken.set(token);
    if (token) this.clearServer('captcha_token');
  }

  private showProblem(err: unknown): void {
    const fields = fieldCodes(err);
    const errors: Partial<Record<Field | 'captcha_token', string>> = {};
    for (const [name, code] of Object.entries(fields)) {
      const field = FIELD_OF_SERVER[name];
      const words = fieldMessage(code);
      if (words && field) errors[field] = words;
    }
    const code = problemCode(err);
    if (code === 'captcha_failed') {
      errors.captcha_token = COPY.D11;
      this.captchaToken.set(null);
      this.captchaReset.update((n) => n + 1);
    }
    if (Object.keys(errors).length) {
      // A common password is cleared and focused (section 6); every other value stays.
      if (errors.password) this.form.controls.password.reset('', { emitEvent: false });
      this.serverErrors.set(errors);
      this.focusFirstError();
      return;
    }
    this.formError.set(formMessage(err));
  }

  private clearServer(name: Field | 'captcha_token'): void {
    if (!this.serverErrors()[name]) return;
    this.serverErrors.update((errors) => {
      const rest = { ...errors };
      delete rest[name];
      return rest;
    });
  }

  private focusFirstError(): void {
    const first = ORDER.find((n) => this.error(n));
    if (!first) return;
    queueMicrotask(() =>
      this.host.nativeElement.querySelector<HTMLElement>(`#${IDS[first]}`)?.focus(),
    );
  }
}

/** A name of only spaces is no name. */
function notBlank(control: { value: unknown }) {
  return String(control.value ?? '').trim() ? null : { required: true };
}
