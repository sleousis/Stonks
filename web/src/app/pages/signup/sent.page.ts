import {
  ChangeDetectionStrategy,
  Component,
  afterNextRender,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from './public-sheet';
import { ResendButton } from './resend-button';
import { COPY, sentTo } from './signup-copy';
import { SignupState } from './signup-state';

/**
 * Check your email (`/signup/sent`, section 5.4). The next step happens in
 * another app, so this page names the address typed (from the form, never
 * the server), how long the link lasts, and the two ways out.
 */
@Component({
  selector: 'app-signup-sent-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, ResendButton, RouterLink, FormsModule, TranslatePipe],
  template: `
    <app-public-sheet [heading]="copy.D1" headingId="sent-title">
      <p class="lead">{{ email ? sentTo(email) : (copy.D2a | t) }}</p>
      <ol class="next">
        <li>{{ 'Open the email from Stonks.' | t }}</li>
        <li>{{ 'Tap the link, then tap Confirm my email.' | t }}</li>
        <li>{{ 'Sign in and set up your authenticator app.' | t }}</li>
      </ol>
      @if (email) {
        <app-resend-button [email]="email" [waitFirst]="true" />
      } @else {
        <div class="field">
          <label for="sent-email">{{ 'Email' | t }}</label>
          <input
            id="sent-email"
            class="input"
            type="email"
            autocomplete="email"
            autocapitalize="off"
            spellcheck="false"
            [ngModel]="typed()"
            (ngModelChange)="typed.set($event.trim())"
          />
        </div>
        <app-resend-button [email]="typed() || null" />
      }
      <div class="links">
        <a class="text-link" routerLink="/signup">{{ copy.D2b.other | t }}</a>
        <a class="text-link quiet" routerLink="/login">{{ 'Sign in' | t }}</a>
      </div>
    </app-public-sheet>
  `,
  styles: `
    .next {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding-left: var(--space-5);
      color: var(--ink-2);
    }
  `,
})
export class SignupSentPage {
  protected readonly copy = COPY;
  protected readonly sentTo = sentTo;
  protected readonly email = inject(SignupState).email();
  protected readonly typed = signal('');
  private readonly sheet = viewChild.required(PublicSheet);

  constructor() {
    // The Create account button that had focus is gone: land on the heading
    // so a screen reader hears the outcome first (WCAG 2.4.3, 4.1.3).
    afterNextRender(() => this.sheet().focusHeading());
  }
}
