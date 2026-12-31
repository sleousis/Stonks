import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';

import { BusyButton } from '../../shared/ui/busy-button';
import { AuthService } from '../../api/auth.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { COPY, formMessage, sendAgainIn } from './signup-copy';

/** Seconds between two sends (section 6: "Send the link again"). */
export const RESEND_WAIT_S = 60;

/**
 * "Send it again": asks for a new confirmation link for `email`, then waits
 * 60 s with the seconds left in its label. The answer is the same whether
 * or not the address has an account, so the only message is "sent".
 */
@Component({
  selector: 'app-resend-button',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe],
  template: `
    <button
      type="button"
      class="btn wide"
      [disabled]="left() > 0 || !email()"
      [appBusy]="busy()"
      (click)="send()"
    >
      {{ label() }}
    </button>
    <p class="resend-status" role="status">
      @if (problem(); as p) {
        <span class="resend-problem">{{ p }}</span>
      } @else if (sent()) {
        {{ 'A new link is on its way. Only the newest link works.' | t }}
      }
    </p>
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
    }
    .wide {
      width: 100%;
      min-height: var(--touch-min);
    }
    .resend-status {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .resend-status:empty {
      display: none;
    }
    .resend-problem {
      color: var(--ink);
      font-weight: var(--weight-medium);
    }
  `,
})
export class ResendButton {
  private readonly auth = inject(AuthService);

  readonly email = input<string | null>(null);
  readonly text = input<string>(COPY.D2b.send);
  /** Start with the wait running (the form just sent the first link). */
  readonly waitFirst = input(false);

  protected readonly busy = signal(false);
  protected readonly sent = signal(false);
  protected readonly problem = signal<string | null>(null);
  protected readonly left = signal(0);
  protected readonly label = computed(() =>
    this.left() > 0 ? sendAgainIn(this.left()) : t(this.text()),
  );
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.stop());
    queueMicrotask(() => {
      if (this.waitFirst()) this.startWait();
    });
  }

  protected async send(): Promise<void> {
    const email = this.email();
    if (!email || this.busy() || this.left() > 0) return;
    this.busy.set(true);
    this.problem.set(null);
    try {
      await this.auth.resend(email);
      this.sent.set(true);
      this.startWait();
    } catch (err) {
      this.problem.set(formMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  private startWait(): void {
    this.stop();
    this.left.set(RESEND_WAIT_S);
    this.timer = setInterval(() => {
      const next = this.left() - 1;
      this.left.set(Math.max(0, next));
      if (next <= 0) this.stop();
    }, 1000);
  }

  private stop(): void {
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = null;
  }
}
