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
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from './public-sheet';
import { ResendButton } from './resend-button';
import { COPY, formMessage, problemCode, tokenFromFragment } from './signup-copy';

export type VerifyStep = 'ready' | 'verified' | 'used' | 'invalid';

/**
 * Confirm email (`/signup/verify#t=...`, section 5.5). The token rides in
 * the fragment, so no server log sees it, and is spent only on the tap:
 * a mail scanner that opens the link spends nothing. Confirming never
 * signs anyone in.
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
        @case ('verified') {
          <p class="lead" role="status">{{ copy.D12a.body | t }}</p>
          <a class="btn btn-primary wide" routerLink="/login">{{ copy.D12a.action | t }}</a>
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
      <div class="links">
        <a class="text-link quiet" routerLink="/login">{{ 'Back to sign-in' | t }}</a>
      </div>
    </app-public-sheet>
  `,
})
export class SignupVerifyPage implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly location = inject(Location);
  private readonly sheet = viewChild.required(PublicSheet);

  protected readonly copy = COPY;
  protected readonly step = signal<VerifyStep>('ready');
  protected readonly busy = signal(false);
  protected readonly problem = signal<string | null>(null);
  protected readonly typed = signal('');
  private token: string | null = null;

  protected heading(): string {
    switch (this.step()) {
      case 'verified':
        return msg('Email confirmed');
      case 'used':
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
      this.go('verified');
    } catch (err) {
      const code = problemCode(err);
      if (code === 'link_used') this.go('used');
      else if (code === 'link_invalid') this.go('invalid');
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
