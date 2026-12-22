import {
  ChangeDetectionStrategy,
  Component,
  type OnInit,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { Location } from '@angular/common';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { AuthService } from '../../api/auth.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from '../signup/public-sheet';
import { COPY, formMessage, problemCode, tokenFromFragment } from '../signup/signup-copy';
import { formatDateTime } from '../../core/format/format';

/** Which emailed link this page spends (route data `kind`). */
export type LinkKind = 'mfa-recovery' | 'alert-email';
export type LinkStep = 'ready' | 'done' | 'used' | 'invalid';

interface LinkCopy {
  readonly title: string;
  readonly lead: string;
  readonly action: string;
  readonly path: string;
}

const COPY_BY_KIND: Record<LinkKind, LinkCopy> = {
  'mfa-recovery': {
    title: msg('Reset two-step sign-in'),
    lead: msg(
      'Tap the button to confirm that you lost both your authenticator app and your recovery codes. The reset then waits, and a signed-in device can cancel it.',
    ),
    action: msg('Confirm the reset'),
    path: '/recovery/confirm',
  },
  'alert-email': {
    title: msg('Confirm the alert address'),
    lead: msg('Tap the button to get Stonks alert emails at this address.'),
    action: msg('Confirm this address'),
    path: '/alert-email/confirm',
  },
};

/**
 * Spends an emailed link that proves a mailbox (`/recovery/confirm#t=...`
 * for a lost second factor, REQ-ACCT-REG-15, and `/alert-email/confirm#t=...`
 * for a new alert address, REQ-NOTIF-MAIL-8). Like the sign-up link, the
 * token rides in the fragment and is spent only on the tap, so a mail
 * scanner that opens the link spends nothing. Never signs anyone in.
 */
@Component({
  selector: 'app-link-confirm-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, RouterLink, TranslatePipe],
  template: `
    <app-public-sheet [heading]="heading()" headingId="link-title">
      @if (problem(); as p) {
        <p class="callout" data-tone="error" role="alert">{{ p }}</p>
      }
      @switch (step()) {
        @case ('ready') {
          <p class="lead">{{ text().lead | t }}</p>
          <button
            type="button"
            class="btn btn-primary wide"
            [disabled]="busy()"
            [attr.aria-busy]="busy()"
            (click)="confirm()"
          >
            {{ busy() ? ('Checking…' | t) : (text().action | t) }}
          </button>
        }
        @case ('done') {
          <p class="lead" role="status">{{ doneText() }}</p>
        }
        @case ('used') {
          <p class="lead">{{ copy.D13 | t }}</p>
        }
        @case ('invalid') {
          <p class="lead">
            {{ 'This link has expired or was replaced by a newer one. Ask for a new link.' | t }}
          </p>
        }
      }
      <div class="links">
        <a class="text-link quiet" routerLink="/login">{{ 'Back to sign-in' | t }}</a>
      </div>
    </app-public-sheet>
  `,
})
export class LinkConfirmPage implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly route = inject(ActivatedRoute);
  private readonly location = inject(Location);
  private readonly sheet = viewChild.required(PublicSheet);

  protected readonly copy = COPY;
  protected readonly kind = signal<LinkKind>('alert-email');
  protected readonly text = computed(() => COPY_BY_KIND[this.kind()]);
  protected readonly step = signal<LinkStep>('ready');
  protected readonly busy = signal(false);
  protected readonly problem = signal<string | null>(null);
  private readonly dueAt = signal<string | null>(null);
  private token: string | null = null;

  protected heading(): string {
    switch (this.step()) {
      case 'used':
        return msg('Link already used');
      case 'invalid':
        return msg('Link expired');
      default:
        return this.text().title;
    }
  }

  protected doneText(): string {
    if (this.kind() === 'alert-email')
      return t('Done. Stonks alert emails come to this address now.');
    const due = this.dueAt();
    const when = due ? formatDateTime(due) : '';
    return t(
      'Confirmed. Two-step sign-in resets at your first sign-in after {when}. Every device on the account was told.',
      { when },
    );
  }

  ngOnInit(): void {
    const kind = this.route.snapshot.data['kind'] as LinkKind | undefined;
    if (kind) this.kind.set(kind);
    this.token = tokenFromFragment(this.route.snapshot.fragment);
    // Keep the token out of the address bar and history once it is read.
    if (this.token) this.location.replaceState(this.text().path);
    else this.step.set('invalid');
  }

  protected async confirm(): Promise<void> {
    if (this.busy() || !this.token) return;
    this.busy.set(true);
    this.problem.set(null);
    try {
      if (this.kind() === 'mfa-recovery') {
        const answer = await this.auth.confirmMfaRecovery(this.token);
        this.dueAt.set(answer.due_at ?? null);
      } else {
        await this.auth.confirmAlertEmail(this.token);
      }
      this.go('done');
    } catch (err) {
      const code = problemCode(err);
      if (code === 'link_used') this.go('used');
      else if (code === 'link_invalid') this.go('invalid');
      else this.problem.set(formMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  private go(step: LinkStep): void {
    this.step.set(step);
    queueMicrotask(() => this.sheet().focusHeading());
  }
}
