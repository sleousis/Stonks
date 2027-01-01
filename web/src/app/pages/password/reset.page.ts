import {
  ChangeDetectionStrategy,
  Component,
  type OnInit,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { Location } from '@angular/common';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { AuthService } from '../../api/auth.service';
import { PASSWORD_MAX, PASSWORD_MIN, passwordPolicy } from '../../core/auth/passwords';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from '../signup/public-sheet';
import {
  COPY,
  fieldCodes,
  fieldMessage,
  formMessage,
  problemCode,
  tokenFromFragment,
} from '../signup/signup-copy';

type ResetStep = 'form' | 'done' | 'used' | 'invalid';

/**
 * Choose a new password (`/password/reset#t=...`, section 5.9). Spends the
 * link, signs out every session and token, then sends the person to sign
 * in. The second factor stays as it is: an account that has one also
 * enters a code or a recovery code before the new password is set.
 *
 * With route data `kind: 'invite'` (`/password/invite#t=...`) it is the first
 * password of a person an admin added (REQ-UX-HELP-8): no account has a
 * second factor yet, and a new link comes from the admin.
 */
@Component({
  selector: 'app-reset-password-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, ReactiveFormsModule, RouterLink, TranslatePipe],
  template: `
    <app-public-sheet [heading]="heading()" headingId="reset-title">
      @switch (step()) {
        @case ('form') {
          @if (invite) {
            <p class="lead">{{ copy.D18c.lead | t }}</p>
          }
          @if (error(); as e) {
            <p class="callout" data-tone="error" role="alert">{{ e }}</p>
          }
          <form class="ps-form" [formGroup]="form" (ngSubmit)="save()" novalidate>
            <div class="field">
              <label for="reset-new">{{
                invite ? (copy.F5.label | t) : ('New password' | t)
              }}</label>
              <div class="with-toggle">
                <input
                  id="reset-new"
                  class="input"
                  formControlName="password"
                  autocomplete="new-password"
                  autocapitalize="off"
                  spellcheck="false"
                  [type]="show() ? 'text' : 'password'"
                  [attr.aria-invalid]="!!fieldError()"
                  [attr.aria-describedby]="
                    fieldError() ? 'reset-hint reset-new-error' : 'reset-hint'
                  "
                />
                <button
                  type="button"
                  class="btn"
                  [attr.aria-pressed]="show()"
                  aria-controls="reset-new"
                  (click)="show.set(!show())"
                >
                  {{ show() ? ('Hide' | t) : ('Show' | t) }}
                  <span class="visually-hidden">{{ 'password' | t }}</span>
                </button>
              </div>
              <span id="reset-hint" class="hint">{{ copy.F5.help | t }}</span>
              @if (fieldError(); as e) {
                <span id="reset-new-error" class="error">{{ e }}</span>
              }
            </div>
            @if (needsFactor()) {
              <div class="field">
                <label for="reset-code">{{
                  useRecovery() ? ('Recovery code' | t) : ('Code from your authenticator app' | t)
                }}</label>
                <input
                  id="reset-code"
                  class="input"
                  formControlName="code"
                  autocapitalize="off"
                  spellcheck="false"
                  [attr.inputmode]="useRecovery() ? 'text' : 'numeric'"
                  [attr.autocomplete]="useRecovery() ? 'off' : 'one-time-code'"
                  [attr.aria-invalid]="!!codeError()"
                  [attr.aria-describedby]="
                    codeError() ? 'reset-factor-hint reset-code-error' : 'reset-factor-hint'
                  "
                />
                <span id="reset-factor-hint" class="hint">{{
                  'A new password never skips two-step sign-in.' | t
                }}</span>
                @if (codeError(); as e) {
                  <span id="reset-code-error" class="error">{{ e }}</span>
                }
                <button type="button" class="text-link" (click)="toggleRecovery()">
                  {{
                    useRecovery()
                      ? ('Use the app code' | t)
                      : ('Lost your phone? Use a recovery code' | t)
                  }}
                </button>
                @if (recoverySent()) {
                  <p class="callout" role="status" data-testid="recovery-sent">
                    {{
                      'Check your email and open the link. Two-step sign-in resets after the wait the email names, unless a signed-in device cancels it. Then ask for a new password link.'
                        | t
                    }}
                  </p>
                } @else if (useRecovery()) {
                  <button
                    type="button"
                    class="text-link"
                    data-testid="lost-both"
                    [disabled]="busy()"
                    (click)="requestRecovery()"
                  >
                    {{ 'Lost the recovery codes too? Reset two-step sign-in by email' | t }}
                  </button>
                }
              </div>
            }
            <button
              type="submit"
              class="btn btn-primary wide"
              [disabled]="busy()"
              [attr.aria-busy]="busy()"
            >
              {{ busy() ? ('Setting password' | t) : (copy.D18b.action | t) }}
            </button>
            @if (!invite) {
              <p class="quiet-line">
                {{ 'Every device signed in to this account is signed out.' | t }}
              </p>
            }
          </form>
        }
        @case ('done') {
          <p class="lead" role="status">{{ (invite ? copy.D18c.done : copy.D18b.done) | t }}</p>
          <a class="btn btn-primary wide" routerLink="/login">{{ 'Sign in' | t }}</a>
        }
        @case ('used') {
          <p class="lead">{{ (invite ? copy.D18c.used : copy.D13) | t }}</p>
          @if (!invite) {
            <a class="btn btn-primary wide" routerLink="/password/forgot">{{
              'Request a new link' | t
            }}</a>
          }
        }
        @case ('invalid') {
          @if (invite) {
            <p class="lead">{{ copy.D18c.invalid | t }}</p>
          } @else {
            <p class="lead">
              {{ 'This link has expired or was replaced by a newer one. Ask for a new link.' | t }}
            </p>
            <a class="btn btn-primary wide" routerLink="/password/forgot">{{
              'Request a new link' | t
            }}</a>
          }
        }
      }
      <div class="links">
        <a class="text-link quiet" routerLink="/login">{{ 'Back to sign-in' | t }}</a>
      </div>
    </app-public-sheet>
  `,
  styles: `
    .with-toggle {
      display: flex;
      gap: var(--space-2);
    }
    .with-toggle .input {
      flex: 1 1 auto;
      min-width: 0;
    }
    .with-toggle .btn {
      flex: none;
      min-width: 4.5rem;
    }
  `,
})
export class ResetPasswordPage implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly route = inject(ActivatedRoute);
  private readonly location = inject(Location);
  private readonly fb = inject(NonNullableFormBuilder);
  private readonly sheet = viewChild.required(PublicSheet);

  protected readonly copy = COPY;
  /** An invite, not a reset: see the class comment. */
  protected readonly invite = this.route.snapshot.data?.['kind'] === 'invite';
  protected readonly step = signal<ResetStep>('form');
  protected readonly busy = signal(false);
  protected readonly show = signal(false);
  protected readonly error = signal<string | null>(null);
  private readonly serverError = signal<string | null>(null);
  private token: string | null = null;

  /** The account has a second factor: the reset also needs a code (REQ-ACCT-REG-8). */
  protected readonly needsFactor = signal(false);
  protected readonly useRecovery = signal(false);
  protected readonly codeError = signal<string | null>(null);
  /** The lost second factor link was mailed (REQ-ACCT-REG-15). */
  protected readonly recoverySent = signal(false);

  protected readonly form = this.fb.group({
    password: ['', [Validators.required, passwordPolicy(PASSWORD_MIN, PASSWORD_MAX)]],
    code: [''],
  });

  constructor() {
    this.form.controls.password.valueChanges.subscribe(() => this.serverError.set(null));
  }

  ngOnInit(): void {
    this.token = tokenFromFragment(this.route.snapshot.fragment);
    if (this.token)
      this.location.replaceState(this.invite ? '/password/invite' : '/password/reset');
    else this.step.set('invalid');
  }

  protected heading(): string {
    switch (this.step()) {
      case 'done':
        return this.invite ? COPY.D18c.doneTitle : msg('Password changed');
      case 'used':
        return msg('Link already used');
      case 'invalid':
        return msg('Link expired');
      default:
        return this.invite ? COPY.D18c.title : COPY.D18b.title;
    }
  }

  protected fieldError(): string | null {
    const server = this.serverError();
    if (server) return server;
    const c = this.form.controls.password;
    if (!c.touched || c.valid) return null;
    return t(c.getError('password') === 'too_long' ? COPY.D7.long : COPY.D7.short);
  }

  protected async save(): Promise<void> {
    if (this.busy() || !this.token) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const factor = this.form.controls.code.value.trim();
    if (this.needsFactor() && !factor) {
      this.codeError.set(this.useRecovery() ? t('Enter a recovery code.') : t('Enter the code.'));
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    this.codeError.set(null);
    try {
      const password = this.form.controls.password.value;
      if (this.invite) await this.auth.acceptInvite(this.token, password);
      else
        await this.auth.resetPassword(
          this.token,
          password,
          !this.needsFactor()
            ? {}
            : this.useRecovery()
              ? { recovery_code: factor }
              : { code: factor },
        );
      this.form.reset();
      this.go('done');
    } catch (err) {
      const code = problemCode(err);
      const field = fieldCodes(err)['password'];
      if (code === 'second_factor_required') {
        this.needsFactor.set(true);
        queueMicrotask(() => document.getElementById('reset-code')?.focus());
      } else if (code === 'invalid_credentials') {
        this.form.controls.code.reset('');
        this.codeError.set(t("That code didn't work. Try the newest one."));
      } else if (code === 'link_used') this.go('used');
      else if (code === 'link_invalid') this.go('invalid');
      else if (field && fieldMessage(field)) {
        this.form.controls.password.reset('', { emitEvent: false });
        this.serverError.set(fieldMessage(field));
      } else this.error.set(formMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected toggleRecovery(): void {
    this.useRecovery.update((v) => !v);
    this.form.controls.code.reset('');
    this.codeError.set(null);
  }

  /** Lost the password, the app and the recovery codes: mail a recovery link. */
  protected async requestRecovery(): Promise<void> {
    if (this.busy() || !this.token) return;
    this.busy.set(true);
    this.error.set(null);
    this.codeError.set(null);
    try {
      await this.auth.requestMfaRecoveryByResetLink(this.token);
      this.recoverySent.set(true);
    } catch (err) {
      const code = problemCode(err);
      if (code === 'link_used') this.go('used');
      else if (code === 'link_invalid') this.go('invalid');
      else this.error.set(formMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  private go(step: ResetStep): void {
    this.step.set(step);
    queueMicrotask(() => this.sheet().focusHeading());
  }
}
