import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  Injector,
  afterNextRender,
  effect,
  inject,
  linkedSignal,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import { Sheet } from '../../shared/ui/sheet';
import { errorMessage } from '../http/api-error';
import { TranslatePipe } from '../i18n/translate.pipe';
import { WrongCodes } from './clock-hint';
import { SessionService } from './session.service';
import { StepUpService } from './step-up.service';
import { passkeyErrorText } from './webauthn';

/**
 * Renders StepUpService requests: one code field (or a recovery code) in the
 * shared `<app-sheet>` (a card on larger screens, full screen on phones,
 * Escape cancels). Mounted once, in the shell. Opens with the cursor in
 * the code field (UX-47).
 */
@Component({
  selector: 'app-step-up-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, TranslatePipe],
  template: `
    <app-sheet
      [open]="!!request()"
      labelledBy="step-up-title"
      describedBy="step-up-reason"
      (dismiss)="cancel()"
    >
      @if (request(); as req) {
        <form class="sheet-form" (submit)="$event.preventDefault(); submit()">
          <h2 id="step-up-title">{{ 'Confirm it is you' | t }}</h2>
          <p id="step-up-reason" class="sheet-message">{{ req.reason | t }}</p>
          @if (passkeyReady()) {
            <button
              type="button"
              class="btn btn-primary passkey"
              [disabled]="busy()"
              [attr.aria-busy]="busy()"
              (click)="usePasskey()"
            >
              {{ 'Use passkey or fingerprint' | t }}
            </button>
            <p class="or">{{ 'or enter a code' | t }}</p>
          }
          <div class="field">
            @if (useRecovery()) {
              <label for="step-up-recovery">{{ 'Recovery code' | t }}</label>
              <input
                #codeInput
                id="step-up-recovery"
                class="input"
                autocomplete="off"
                autocapitalize="off"
                spellcheck="false"
                maxlength="64"
                [attr.aria-invalid]="error() ? true : null"
                [attr.aria-describedby]="error() ? 'step-up-error' : null"
                [value]="value()"
                (input)="value.set($any($event.target).value)"
              />
            } @else {
              <label for="step-up-code">{{ 'Code from your authenticator app' | t }}</label>
              <input
                #codeInput
                id="step-up-code"
                class="input code"
                inputmode="numeric"
                autocomplete="one-time-code"
                maxlength="8"
                [attr.aria-invalid]="error() ? true : null"
                [attr.aria-describedby]="error() ? 'step-up-error' : null"
                [value]="value()"
                (input)="value.set($any($event.target).value)"
                (paste)="pasteCode($event)"
              />
            }
            @if (error(); as err) {
              <span id="step-up-error" class="error" role="alert">{{ err }}</span>
            }
          </div>
          <button type="button" class="btn btn-ghost switch" (click)="toggleRecovery()">
            {{ useRecovery() ? ('Use the app code instead' | t) : ('Use a recovery code' | t) }}
          </button>
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="cancel()">{{ 'Cancel' | t }}</button>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="busy() || !value().trim()"
              [attr.aria-busy]="busy()"
            >
              {{ busy() ? ('Checking…' | t) : ('Confirm' | t) }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    .code {
      font-size: var(--text-lg);
      letter-spacing: 0.2em;
      font-variant-numeric: tabular-nums;
    }
    .switch {
      justify-self: start;
    }
    .passkey {
      min-height: 44px;
    }
    .or {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class StepUpDialog {
  private readonly stepUp = inject(StepUpService);
  private readonly session = inject(SessionService);
  private readonly injector = inject(Injector);
  private readonly codeInput = viewChild<ElementRef<HTMLInputElement>>('codeInput');

  protected readonly request = this.stepUp.request;
  protected readonly value = linkedSignal({ source: this.request, computation: () => '' });
  protected readonly useRecovery = linkedSignal({
    source: this.request,
    computation: () => false,
  });
  protected readonly error = linkedSignal<unknown, string | null>({
    source: this.request,
    computation: () => null,
  });
  protected readonly busy = signal(false);
  protected readonly passkeyReady = this.session.passkeyReady;
  /** App codes refused in a row, for the clock hint (REQ-ACCT-MFA-11). */
  private readonly wrongCodes = new WrongCodes();

  constructor() {
    effect(() => {
      if (this.request()) untracked(() => this.focusCode());
    });
  }

  /** A pasted code keeps only its digits ("123 456", "123-456"), CHAT-A11Y-18. */
  protected pasteCode(e: ClipboardEvent): void {
    const text = e.clipboardData?.getData('text') ?? '';
    const digits = text.replace(/\D+/g, '');
    if (!digits || digits === text) return;
    e.preventDefault();
    this.value.set(digits.slice(0, 8));
  }

  protected toggleRecovery(): void {
    this.useRecovery.update((v) => !v);
    this.value.set('');
    this.error.set(null);
    this.focusCode();
  }

  protected async submit(): Promise<void> {
    const value = this.value().trim();
    if (!value || this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.stepUp.submit(this.useRecovery() ? { recovery_code: value } : { code: value });
      this.wrongCodes.reset();
    } catch (err) {
      this.error.set(this.useRecovery() ? errorMessage(err) : this.wrongCodes.message(err));
      // The alert says what went wrong; the cursor goes back to the code, ready to retype.
      this.focusCode(true);
    } finally {
      this.busy.set(false);
    }
  }

  protected async usePasskey(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.stepUp.submitPasskey();
    } catch (err) {
      this.error.set(passkeyErrorText(err) ?? errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected cancel(): void {
    this.stepUp.cancel();
  }

  /** Once the field is on screen, put the cursor in it (and select what was typed). */
  private focusCode(select = false): void {
    afterNextRender(
      () => {
        const field = this.codeInput()?.nativeElement;
        field?.focus();
        if (select) field?.select();
      },
      { injector: this.injector },
    );
  }
}
