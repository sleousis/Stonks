import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import { HaltsService } from '../../api/halts.service';
import type { HaltView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { BROKER_RUNBOOK_URL } from '../../core/halts/broker-runbook';
import { notCancelledText } from '../../core/halts/halt-cancels';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { toApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { OutagesService } from '../../core/status/outages.service';
import { KILL_ANSWER_MS } from '../../shared/ui/kill-sheet';
import { outageText } from '../../shell/shell-notices';
import { PublicSheet } from '../signup/public-sheet';
import { DeputyPractice } from './deputy-practice';

/** Filled in, so a deputy in a hurry stops with one press and one yes. */
export const DEPUTY_REASON = msg('Stopped by the deputy.');

/**
 * Everything a deputy sees (REQ-OPS-ABS-1, REQ-OPS-ABS-2): whether trading
 * is stopped, what is down, and one button that stops every portfolio. It
 * never says trading is stopped unless the server said so, and a press that
 * got no answer points to the broker. Starting again is an admin's job.
 */
@Component({
  selector: 'app-deputy-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DeputyPractice, PublicSheet, TranslatePipe],
  template: `
    <app-public-sheet [heading]="heading" headingId="deputy-title" [stamp]="stamp">
      <p class="lead state" role="status" [attr.data-state]="state()">{{ stateText() | t }}</p>
      @if (halts.status() === 'unknown') {
        <p class="callout" data-tone="warn">
          {{ 'Stonks did not answer, so this may be out of date.' | t }}
        </p>
      }
      @if (notCancelled(); as left) {
        <p class="callout" data-tone="warn" role="status">
          <strong>{{ left }}</strong> {{ 'Stonks tries again every few minutes.' | t }}
        </p>
      }
      <p>
        {{
          'Stopping holds back every new order, for everyone, and cancels orders that still wait at the broker. Nothing that is already owned gets sold.'
            | t
        }}
      </p>
      <p>{{ 'You cannot start trading again from here. An admin does that.' | t }}</p>

      <div class="field">
        <label for="deputy-reason">{{ 'Reason' | t }}</label>
        <input
          id="deputy-reason"
          class="input"
          maxlength="500"
          [value]="reason()"
          (input)="reason.set($any($event.target).value)"
        />
      </div>

      @if (failure(); as f) {
        <div class="callout" data-tone="error" role="alert">
          <p>
            <strong>{{ f.headline }}</strong> {{ f.why }}
          </p>
          <p>
            <a [href]="runbookUrl" target="_blank" rel="noopener">{{
              'How to stop at your broker' | t
            }}</a>
          </p>
        </div>
      }

      <button
        type="button"
        class="btn btn-danger wide"
        [disabled]="busy()"
        [attr.aria-busy]="busy()"
        (click)="stop()"
      >
        {{
          busy()
            ? ('Stopping…' | t)
            : state() === 'stopped'
              ? ('Send the stop again' | t)
              : ('Stop all trading' | t)
        }}
      </button>

      @for (o of outages.outages(); track o.key) {
        <p class="callout" data-tone="warn">{{ outageText(o) }}</p>
      }

      <app-deputy-practice />

      <div class="links">
        <button type="button" class="text-link quiet" (click)="signOut()">
          {{ 'Sign out' | t }}
        </button>
      </div>
    </app-public-sheet>
  `,
  styles: `
    .state {
      font-weight: var(--weight-semibold);
    }
    .callout p {
      margin: 0;
    }
  `,
})
export class DeputyPage {
  private readonly api = inject(HaltsService);
  private readonly confirm = inject(ConfirmService);
  private readonly session = inject(SessionService);
  private readonly answerMs = inject(KILL_ANSWER_MS);
  protected readonly halts = inject(HaltStateService);
  protected readonly outages = inject(OutagesService);

  protected readonly heading = msg('Stop all trading');
  protected readonly stamp = msg('Deputy');
  protected readonly outageText = outageText;
  protected readonly runbookUrl = BROKER_RUNBOOK_URL;
  protected readonly reason = signal(t(DEPUTY_REASON));
  protected readonly busy = signal(false);
  protected readonly failure = signal<{ headline: string; why: string } | null>(null);

  /** The stops that cover every portfolio: the only ones a deputy is shown. */
  private readonly global = computed(() =>
    this.halts.active().filter((h) => h.active && h.scope === 'global'),
  );
  /** The orders the stop could not cancel, as a number: whose they are is private. */
  protected readonly notCancelled = computed(() =>
    this.global().map(notCancelledText).filter(Boolean).join(' '),
  );
  protected readonly state = computed(() => {
    if (this.global().some((h) => h.halt === 'all')) return 'stopped';
    if (this.global().length) return 'buys';
    return this.halts.readAt() === null ? 'unknown' : 'running';
  });
  protected readonly stateText = computed(
    () =>
      ({
        stopped: msg('Trading is stopped for everyone.'),
        buys: msg('New buys are stopped for everyone. Sells still go out.'),
        running: msg('Trading is not stopped.'),
        unknown: msg('Checking whether trading is stopped…'),
      })[this.state()],
  );

  protected async stop(): Promise<void> {
    if (this.busy()) return;
    const ok = await this.confirm.confirm({
      title: t('Stop all trading?'),
      message: t('No new orders go out, for anyone, until an admin starts trading again.'),
      confirmLabel: t('Stop all trading'),
      tone: 'danger',
    });
    if (!ok || this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
    try {
      const halt = await this.send();
      if (halt) this.halts.add(halt);
      else {
        this.failure.set({
          headline: t('Trading was NOT confirmed stopped.'),
          why: t('Stonks did not answer in time. Try again, or stop at your broker.'),
        });
      }
    } catch (err) {
      const e = toApiError(err);
      this.failure.set({
        headline: e.isNetwork
          ? t('Trading was NOT confirmed stopped.')
          : t('Trading was NOT stopped.'),
        why: e.message,
      });
    } finally {
      this.busy.set(false);
    }
    void this.halts.refresh();
  }

  /** The stop, or null once the wait runs out. A late answer still lands. */
  private async send(): Promise<HaltView | null> {
    const call = this.api.kill({
      scope: 'global',
      reason: this.reason().trim() || t(DEPUTY_REASON),
      buys_only: false,
    });
    let timer: ReturnType<typeof setTimeout> | undefined;
    const late = new Promise<null>((resolve) => {
      timer = setTimeout(() => resolve(null), this.answerMs);
    });
    const first = await Promise.race([call, late]).finally(() => clearTimeout(timer));
    if (!first) {
      void call.then(
        (halt) => {
          this.halts.add(halt);
          this.failure.set(null);
        },
        () => undefined,
      );
    }
    return first;
  }

  protected async signOut(): Promise<void> {
    await this.session.logout();
  }
}
