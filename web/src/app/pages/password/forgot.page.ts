import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { anyEmail } from '../../core/auth/email';

import { AuthService } from '../../api/auth.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from '../signup/public-sheet';
import { COPY, formMessage, problemCode } from '../signup/signup-copy';

/**
 * Forgot your password (`/password/forgot`, section 5.9): one email field
 * and always the same answer, so the page never says whether an address
 * has an account. Without email the page says to ask an admin instead.
 */
@Component({
  selector: 'app-forgot-password-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, ReactiveFormsModule, RouterLink, TranslatePipe],
  template: `
    <app-public-sheet [heading]="'Reset your password' | t" headingId="forgot-title">
      @if (config.isLoading()) {
        <p class="quiet-line" role="status">{{ 'One moment…' | t }}</p>
      } @else if (noEmail()) {
        <p class="lead">{{ copy.D18 | t }}</p>
        <a class="btn btn-primary wide" routerLink="/login">{{ 'Back to sign-in' | t }}</a>
      } @else if (sent()) {
        <p class="lead" role="status">{{ copy.D18a | t }}</p>
        <p class="quiet-line">
          {{
            'The second factor stays as it is. Lost your phone too? Use a recovery code, or ask an admin.'
              | t
          }}
        </p>
        <a class="btn btn-primary wide" routerLink="/login">{{ 'Back to sign-in' | t }}</a>
      } @else {
        <p class="lead">
          {{ "Enter the email you sign in with. We'll send a link to choose a new password." | t }}
        </p>
        @if (error(); as e) {
          <p class="callout" data-tone="error" role="alert">{{ e }}</p>
        }
        <form class="ps-form" [formGroup]="form" (ngSubmit)="send()" novalidate>
          <div class="field">
            <label for="forgot-email">{{ 'Email' | t }}</label>
            <input
              id="forgot-email"
              class="input"
              type="email"
              formControlName="email"
              autocomplete="username"
              autocapitalize="off"
              spellcheck="false"
              inputmode="email"
              enterkeyhint="send"
              [attr.aria-invalid]="invalid()"
              [attr.aria-describedby]="invalid() ? 'forgot-email-error' : null"
            />
            @if (invalid()) {
              <span id="forgot-email-error" class="error">{{ copy.D5 | t }}</span>
            }
          </div>
          <button
            type="submit"
            class="btn btn-primary wide"
            [disabled]="busy()"
            [attr.aria-busy]="busy()"
          >
            {{ busy() ? ('Sending link' | t) : ('Send link' | t) }}
          </button>
        </form>
        <div class="links">
          <a class="text-link quiet" routerLink="/login">{{ 'Back to sign-in' | t }}</a>
        </div>
      }
    </app-public-sheet>
  `,
})
export class ForgotPasswordPage {
  private readonly auth = inject(AuthService);
  private readonly fb = inject(NonNullableFormBuilder);
  private readonly sheet = viewChild.required(PublicSheet);

  protected readonly copy = COPY;
  protected readonly config = resource({ loader: () => this.auth.signupConfig() });
  /** The server said it cannot send email (config, or a 409 `email_unavailable`). */
  private readonly unavailable = signal(false);
  protected readonly noEmail = computed(
    () =>
      this.unavailable() ||
      (this.config.hasValue() ? this.config.value() : null)?.email_available === false,
  );
  protected readonly sent = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly form = this.fb.group({
    email: ['', [Validators.required, anyEmail, Validators.maxLength(320)]],
  });

  protected invalid(): boolean {
    const c = this.form.controls.email;
    return c.touched && c.invalid;
  }

  protected async send(): Promise<void> {
    if (this.busy()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.auth.forgotPassword(this.form.controls.email.value.trim());
      this.sent.set(true);
      queueMicrotask(() => this.sheet().focusHeading());
    } catch (err) {
      if (problemCode(err) === 'email_unavailable') this.unavailable.set(true);
      else this.error.set(formMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
