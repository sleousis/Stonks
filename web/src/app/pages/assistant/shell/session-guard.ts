import {
  ChangeDetectionStrategy,
  Component,
  Injectable,
  computed,
  inject,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../../core/auth/session.service';
import { errorMessage } from '../../../core/http/api-error';
import { Sheet } from '../../../shared/ui/sheet';
import type { SessionPort } from '../contracts';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

/**
 * SESSION_PORT (CHAT-FAIL-13, CHAT-FAIL-26): a 401 from send or the event
 * stream asks this guard to sign in again. A sign-in sheet opens over the
 * chat, so the typed message and the held send stay where they are; after
 * the password and the code it resolves true and the chat sends the held
 * message and reattaches. Dismissed, it resolves false and the message
 * stays in the box. Several callers at once share one sheet.
 */
@Injectable()
export class SessionGuard implements SessionPort {
  private readonly session = inject(SessionService);
  readonly open = signal(false);
  readonly step = signal<'password' | 'code'>('password');
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly email = computed(() => this.session.me()?.email ?? '');
  private waiting: ((ok: boolean) => void)[] = [];
  private pending: Promise<boolean> | null = null;

  reauthenticate(): Promise<boolean> {
    this.pending ??= new Promise<boolean>((resolve) => {
      this.waiting.push(resolve);
      this.step.set('password');
      this.error.set(null);
      this.open.set(true);
    }).finally(() => (this.pending = null));
    return this.pending;
  }

  async submitPassword(email: string, password: string): Promise<void> {
    if (!email || !password || this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      const next = await this.session.login(email, password);
      if (next === 'verify') this.step.set('code');
      else
        this.error.set(
          t('Finish setting up your second factor on the sign-in page, then come back.'),
        );
    } catch (err) {
      this.error.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  async submitCode(code: string): Promise<void> {
    const clean = code.replace(/\s+/g, '');
    if (!clean || this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.session.verify({ code: clean });
      this.finish(true);
    } catch (err) {
      this.error.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  dismiss(): void {
    this.finish(false);
  }

  private finish(ok: boolean): void {
    this.open.set(false);
    const list = this.waiting;
    this.waiting = [];
    for (const resolve of list) resolve(ok);
  }
}

@Component({
  selector: 'app-session-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, Sheet, FormsModule, RouterLink],
  template: `
    <app-sheet
      [open]="guard.open()"
      labelledBy="reauth-title"
      describedBy="reauth-msg"
      (dismiss)="guard.dismiss()"
    >
      @if (guard.step() === 'password') {
        <form
          class="sheet-form"
          (ngSubmit)="guard.submitPassword(email || guard.email(), password)"
        >
          <h2 id="reauth-title">{{ 'Sign in again' | t }}</h2>
          <p id="reauth-msg" class="sheet-message">{{ kept }}</p>
          <div class="field">
            <label for="reauth-email">{{ 'Email' | t }}</label>
            <input
              id="reauth-email"
              class="input"
              type="email"
              name="email"
              autocomplete="username"
              [ngModel]="email || guard.email()"
              (ngModelChange)="email = $event"
            />
          </div>
          <div class="field">
            <label for="reauth-password">{{ 'Password' | t }}</label>
            <input
              id="reauth-password"
              class="input"
              type="password"
              name="password"
              autocomplete="current-password"
              [(ngModel)]="password"
            />
          </div>
          @if (guard.error(); as e) {
            <p class="field-error" role="alert">{{ e }}</p>
          }
          <div class="sheet-actions">
            <a class="btn btn-ghost" routerLink="/login">{{ 'Use the sign-in page' | t }}</a>
            <button type="button" class="btn" (click)="guard.dismiss()">{{ 'Not now' | t }}</button>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="guard.busy()"
              [attr.aria-busy]="guard.busy()"
            >
              {{ 'Continue' | t }}
            </button>
          </div>
        </form>
      } @else {
        <form class="sheet-form" (ngSubmit)="guard.submitCode(code)">
          <h2 id="reauth-title">{{ 'Enter your code' | t }}</h2>
          <p id="reauth-msg" class="sheet-message">
            {{ 'The 6-digit code from your authenticator app.' | t }} {{ kept }}
          </p>
          <div class="field">
            <label for="reauth-code">{{ 'Code' | t }}</label>
            <input
              id="reauth-code"
              class="input num"
              name="code"
              inputmode="numeric"
              autocomplete="one-time-code"
              maxlength="10"
              [(ngModel)]="code"
            />
          </div>
          @if (guard.error(); as e) {
            <p class="field-error" role="alert">{{ e }}</p>
          }
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="guard.dismiss()">{{ 'Not now' | t }}</button>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="guard.busy()"
              [attr.aria-busy]="guard.busy()"
            >
              {{ 'Sign in' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
})
export class SessionSheet {
  protected readonly guard = inject(SessionGuard);
  protected readonly kept = COPY['C-ERR-9'];
  protected email = '';
  protected password = '';
  protected code = '';
}
