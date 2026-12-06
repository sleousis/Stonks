import {
  ChangeDetectionStrategy,
  Component,
  afterNextRender,
  computed,
  inject,
  resource,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { AuthService } from '../../api/auth.service';
import { PublicSheet } from './public-sheet';
import { COPY } from './signup-copy';
import { SignupState } from './signup-state';

/**
 * Waiting for approval (`/signup/waiting`, section 5.6): an admin reviews
 * the account. Says how the person will hear: by email when the server can
 * send it, otherwise by trying to sign in later.
 */
@Component({
  selector: 'app-signup-waiting-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, RouterLink],
  template: `
    <app-public-sheet heading="Waiting for approval" headingId="waiting-title">
      @if (known() === null) {
        <p class="quiet-line" role="status">One moment…</p>
      } @else {
        <p class="lead">{{ known() ? copy.D17.email : copy.D17.noEmail }}</p>
      }
      <a class="btn btn-primary wide" routerLink="/login">Back to sign-in</a>
    </app-public-sheet>
  `,
})
export class SignupWaitingPage {
  private readonly state = inject(SignupState);
  private readonly auth = inject(AuthService);

  private readonly config = resource({
    params: () => (this.state.emailAvailable() === null ? true : undefined),
    loader: () => this.auth.signupConfig(),
  });
  /** Whether email works: from the form's config, else asked now; unknown reads as no email. */
  protected readonly known = computed<boolean | null>(() => {
    const kept = this.state.emailAvailable();
    if (kept !== null) return kept;
    if (this.config.isLoading()) return null;
    return (this.config.hasValue() ? this.config.value() : null)?.email_available ?? false;
  });
  protected readonly copy = COPY;
  private readonly sheet = viewChild.required(PublicSheet);

  constructor() {
    // Arrived from Create account or a refused sign-in: start at the heading.
    afterNextRender(() => this.sheet().focusHeading());
  }
}
