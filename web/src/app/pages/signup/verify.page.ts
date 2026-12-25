import {
  ChangeDetectionStrategy,
  Component,
  type OnInit,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { Location } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { AuthService } from '../../api/auth.service';
import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from './public-sheet';
import { ResendButton } from './resend-button';
import { SignupState } from './signup-state';
import { COPY, formMessage, problemCode, tokenFromFragment } from './signup-copy';

export type VerifyStep = 'ready' | 'used' | 'used_signed_in' | 'invalid';

/**
 * Confirm email (`/signup/verify#t=...`, section 5.5). The token rides in
 * the fragment, so no server log sees it, and is spent only on the tap:
 * a mail scanner that opens the link spends nothing. Confirming never
 * signs anyone in: it goes to the sign-in form, which says the email is
 * confirmed. A used link leads on: to Today for someone signed in, else to
 * sign-in (REQ-UX-STATE-5).
 */
@Component({
  selector: 'app-signup-verify-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, ResendButton, RouterLink, FormsModule, TranslatePipe],
  template: `
    <app-public-sheet [heading]="heading()" headingId="verify-title">
      @if (problem(); as p) {
        <p class="callout" data-tone="error" role="alert">{{ p }}</p>
      }
      @switch (step()) {
        @case ('ready') {
          <p class="lead">{{ 'Tap the button to finish creating your account.' | t }}</p>
          <button
            type="button"
            class="btn btn-primary wide"
            [disabled]="busy()"
            [attr.aria-busy]="busy()"
            (click)="confirm()"
          >
            {{ (busy() ? copy.D12.busy : copy.D12.action) | t }}
          </button>
        }
        @case ('used_signed_in') {
          <p class="lead">{{ copy.D13a.body | t }}</p>
          <a class="btn btn-primary wide" routerLink="/">{{ copy.D13a.action | t }}</a>
        }
        @case ('used') {
          <p class="lead">{{ copy.D13 | t }}</p>
          <a class="btn btn-primary wide" routerLink="/login">{{ 'Sign in' | t }}</a>
        }
        @case ('invalid') {
          <p class="lead">{{ copy.D14.body | t }}</p>
          <div class="field">
            <label for="verify-email">{{ 'Email' | t }}</label>
            <input
              id="verify-email"
              class="input"
              type="email"
              autocomplete="email"
              autocapitalize="off"
              spellcheck="false"
              [ngModel]="typed()"
              (ngModelChange)="typed.set($event.trim())"
            />
          </div>
          <app-resend-button [email]="typed() || null" [text]="copy.D14.action" />
        }
      }
      @if (step() !== 'used_signed_in') {
        <div class="links">
          <a class="text-link quiet" routerLink="/login">{{ 'Back to sign-in' | t }}</a>
        </div>
      }
    </app-public-sheet>
  `,
})
export class SignupVerifyPage implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly session = inject(SessionService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly location = inject(Location);
  private readonly sheet = viewChild.required(PublicSheet);

  protected readonly copy = COPY;
  protected readonly step = signal<VerifyStep>('ready');
  protected readonly busy = signal(false);
  protected readonly problem = signal<string | null>(null);
  /** Starts from the address typed at sign-up in this tab, so it is not asked twice (WCAG 3.3.7). */
  protected readonly typed = signal(inject(SignupState).email() ?? '');
  private token: string | null = null;

  protected heading(): string {
    switch (this.step()) {
      case 'used':
      case 'used_signed_in':
        return msg('Link already used');
      case 'invalid':
        return msg('Link expired');
      default:
        return COPY.D12.title;
    }
  }

  ngOnInit(): void {
    this.token = tokenFromFragment(this.route.snapshot.fragment);
    // Keep the token out of the address bar and history once it is read.
    if (this.token) this.location.replaceState('/signup/verify');
    else this.step.set('invalid');
  }

  protected async confirm(): Promise<void> {
    if (this.busy() || !this.token) return;
    this.busy.set(true);
    this.problem.set(null);
    try {
      const answer = await this.auth.confirmEmail(this.token);
      if (answer.status === 'awaiting_approval') {
        await this.router.navigate(['/signup/waiting']);
        return;
      }
      await this.router.navigate(['/login'], { queryParams: { confirmed: 1 } });
    } catch (err) {
      const code = problemCode(err);
      if (code === 'link_used') {
        const status = await this.session.load();
        this.go(status === 'signed-in' ? 'used_signed_in' : 'used');
      } else if (code === 'link_invalid') this.go('invalid');
      else this.problem.set(formMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  private go(step: VerifyStep): void {
    this.step.set(step);
    queueMicrotask(() => this.sheet().focusHeading());
  }
}
