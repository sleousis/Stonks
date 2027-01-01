import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { RESUME_CONFIRMATION } from '../../api/halts.service';
import type { ResumeChecksView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import type { TicketLine } from '../../core/confirm/confirm.service';
import { errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ModeStamp } from './mode-stamp';
import { Sheet, TypedConfirm, typedMatches } from './sheet';
import { StatusPill } from './status-pill';
import { BusyButton } from './busy-button';

/** What starts trading again: lifting a kill switch, or clearing a breaker. */
export type RestartAction = 'resume' | 'clear';

export interface ResumeRequest {
  /** Ticket lines: who it covers, what it stopped, since when. */
  lines: readonly TicketLine[];
  /** Any covered portfolio trades real money. */
  live: boolean;
  /** `resume` (a kill switch, the default) or `clear` (a breaker or operational halt). */
  action?: RestartAction;
  /** How many halts the ticket ends (the clear button says "Clear halts" for more than one). */
  count?: number;
}

/** What the person confirmed: the reason, and whether they resume past a failed check. */
export interface ResumeAnswer {
  reason: string;
  overrideChecks: boolean;
}

/** The resume checks: still loading, could not be read, or the answer. */
export type ChecksState = 'loading' | 'error' | ResumeChecksView;

interface Open extends ResumeRequest {
  resolve: (answer: ResumeAnswer | null) => void;
}

/** Paper resumes in one tap: the reason the audit log keeps for it (PO-07). */
export const PAPER_RESUME_REASON = msg('Resumed by me.');

/** A fresh code is six digits; the ticket sends itself once the sixth is in (F138). */
const CODE_LENGTH = 6;

const CHECK_LABEL: Record<string, string> = {
  broker: msg('Broker'),
  gateway_up: msg('Gateway up'),
  last_reconcile_clean: msg('Last reconcile clean'),
  account_readable: msg('Account readable'),
  equity_cover: msg('Equity covers the largest position'),
  other_portfolios: msg("Other people's portfolios"),
};

/**
 * The one ticket for starting trading again (UX-51, F8, F138): lifting a
 * kill switch (`resume`) or clearing a breaker (`clear`), from the Halts
 * page and the session strip alike. It reads as an order ticket: what
 * starts again and for whom, with the PAPER or LIVE stamp.
 *
 * - Real money gets the live ticket: the LIVE stamp, the 2px brass frame
 *   and the brass confirm. Red stays for stopping and destroying.
 * - Paper resumes in one tap: the reason is filled in and there is no
 *   phrase to type (PO-07).
 * - A live resume asks for a reason and the typed words RESUME TRADING,
 *   and above them shows the resume checks (roadmap 23.15). A failed check
 *   shows on paper too and needs a ticked override.
 * - Real money needs a fresh second factor, to resume and to clear (PORT3,
 *   PORT4). When the session's code is stale the code field sits inside the
 *   ticket, so the ticket stays in view, and the ticket sends itself at the
 *   sixth digit once everything else is in. Paper never asks for a code.
 * - A clear asks for a reason (kept in the audit log), paper or live.
 *
 * The page hosts one, calls `open()` and, for a resume, `setChecks()`.
 * `open()` resolves to the answer, or null when cancelled.
 */
@Component({
  selector: 'app-resume-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, Sheet, TypedConfirm, ModeStamp, StatusPill, RouterLink, TranslatePipe],
  template: `
    <app-sheet
      [open]="!!current()"
      [wide]="true"
      labelledBy="resume-title"
      describedBy="resume-message"
      (dismiss)="answer(false)"
    >
      @if (current(); as req) {
        <form class="sheet-form" novalidate (submit)="$event.preventDefault(); answer(true)">
          <h2 id="resume-title">{{ title() }}</h2>
          <div class="ticket" [class.live]="req.live" role="group" [attr.aria-label]="kind()">
            <p class="ticket-head">
              <span class="ticket-kind">{{ kind() }}</span>
              <app-mode-stamp [live]="req.live" />
            </p>
            <dl class="ticket-lines">
              @for (line of req.lines; track line.label) {
                <div>
                  <dt>{{ line.label | t }}</dt>
                  <dd>{{ line.value }}</dd>
                </div>
              }
            </dl>
            @if (needsCode()) {
              <div class="field ticket-code">
                @if (useRecovery()) {
                  <label for="resume-recovery">{{ 'Recovery code' | t }}</label>
                  <input
                    id="resume-recovery"
                    class="input"
                    autocomplete="off"
                    autocapitalize="off"
                    spellcheck="false"
                    maxlength="64"
                    [attr.aria-invalid]="codeError() ? true : null"
                    [attr.aria-describedby]="codeError() ? 'resume-code-error' : 'resume-code-hint'"
                    [value]="code()"
                    (input)="setCode($any($event.target).value)"
                  />
                } @else {
                  <label for="resume-code">{{ 'Code from your authenticator app' | t }}</label>
                  <input
                    id="resume-code"
                    class="input code"
                    inputmode="numeric"
                    autocomplete="one-time-code"
                    maxlength="8"
                    [attr.aria-invalid]="codeError() ? true : null"
                    [attr.aria-describedby]="codeError() ? 'resume-code-error' : 'resume-code-hint'"
                    [value]="code()"
                    (input)="setCode($any($event.target).value)"
                  />
                }
                @if (codeError(); as err) {
                  <p id="resume-code-error" class="error" role="alert">{{ err }}</p>
                } @else {
                  <p id="resume-code-hint" class="hint">{{ codeHint() }}</p>
                }
                <button type="button" class="btn btn-link switch" (click)="toggleRecovery()">
                  {{
                    useRecovery() ? ('Use the app code instead' | t) : ('Use a recovery code' | t)
                  }}
                </button>
              </div>
            }
          </div>
          <p id="resume-message" class="sheet-message">
            {{ message() }}
          </p>
          @if (isResume() && (req.live || failed())) {
            <section class="checks" aria-labelledby="resume-checks-title">
              <h3 id="resume-checks-title">{{ 'Checks before resuming' | t }}</h3>
              @switch (stateKind()) {
                @case ('loading') {
                  <p class="hint" role="status">{{ 'Checking the broker...' | t }}</p>
                }
                @case ('error') {
                  <p class="hint" role="status">
                    {{
                      'The checks could not be read. The server runs them again when you resume.'
                        | t
                    }}
                  </p>
                }
                @default {
                  @if (checkList().length === 0) {
                    <p class="hint">
                      {{ 'No portfolio here trades at a real broker. Nothing to check.' | t }}
                    </p>
                  } @else {
                    <ul class="check-list">
                      @for (c of checkList(); track c.name + (c.portfolio_id ?? '')) {
                        <li [class.fail]="c.passed === false" [class.ok]="c.passed === true">
                          <strong>{{ label(c.name) }}</strong>
                          <app-status-pill
                            class="check-pill"
                            form="receipt"
                            [status]="
                              c.passed === true ? 'pass' : c.passed === false ? 'fail' : 'not_yet'
                            "
                            [label]="spoken(c.passed)"
                          />
                          @if (c.portfolio_id) {
                            <span class="muted">{{ portfolios.nameOf(c.portfolio_id) }}</span>
                          }
                          <span class="check-detail">{{ c.detail }}</span>
                        </li>
                      }
                    </ul>
                  }
                  @if (failed()) {
                    <label class="override check" for="resume-override">
                      <input
                        id="resume-override"
                        type="checkbox"
                        [checked]="override()"
                        (change)="override.set($any($event.target).checked)"
                      />
                      {{
                        'Resume anyway. I know why these checks failed (kept in the audit log).' | t
                      }}
                    </label>
                  }
                }
              }
            </section>
          }
          @if (asksReason()) {
            <div class="field">
              <label for="resume-reason">{{ 'Reason' | t }}</label>
              <textarea
                id="resume-reason"
                class="input"
                rows="2"
                maxlength="500"
                aria-describedby="resume-reason-hint"
                [attr.aria-invalid]="tried() && !reason().trim()"
                [value]="reason()"
                (input)="reason.set($any($event.target).value)"
              ></textarea>
              @if (tried() && !reason().trim()) {
                <p id="resume-reason-hint" class="error" role="alert">
                  {{ 'Say why it is safe to trade again.' | t }}
                </p>
              } @else {
                <p id="resume-reason-hint" class="hint">{{ 'Kept in the audit log.' | t }}</p>
              }
            </div>
          }
          @if (isResume() && req.live) {
            <app-typed-confirm inputId="resume-typed" [phrase]="phrase" [(value)]="typed" />
          }
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="answer(false)">{{ 'Cancel' | t }}</button>
            <!-- Brass when real money trades again, the primary button on paper. Never red. -->
            <button
              type="submit"
              class="btn"
              [class.btn-live]="req.live"
              [class.btn-primary]="!req.live"
              [disabled]="!canConfirm()"
              [appBusy]="verifying()"
            >
              {{ confirmLabel() }}
            </button>
          </div>
          @if (allHaltsLink()) {
            <!-- Every halt and its history, from the ticket the red bar opens (F85). -->
            <p class="all-halts">
              <a class="text-link" routerLink="/ops/halts" (click)="answer(false)">{{
                'See all halts' | t
              }}</a>
            </p>
          }
        </form>
      }
    </app-sheet>
  `,
  styles: `
    /* Opened from the red bar, the ticket must not inherit the chrome's
       stamp ink or the band's white text: it is a page surface (F85). */
    :host {
      --stamp-ink: initial;
      color: var(--ink);
    }
    .all-halts {
      margin: 0;
      font-size: var(--text-sm);
    }
    .checks h3 {
      margin: 0 0 var(--space-1);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      color: var(--ink-2);
    }
    .check-list {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .check-list li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-2);
      align-items: center;
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .check-list li:last-child {
      border-bottom: 0;
    }
    .check-pill {
      margin-inline-start: auto;
    }
    .check-detail {
      flex-basis: 100%;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .override {
      align-items: flex-start;
      min-height: var(--touch-min);
      margin-top: var(--space-2);
      font-size: var(--text-sm);
    }
    textarea.input {
      min-height: 4.5rem;
      padding: var(--space-2) var(--space-3);
      resize: vertical;
    }
    /* The code step lives on the ticket, under a dashed tear like its head. */
    .ticket-code {
      margin-top: var(--space-1);
      padding-top: var(--space-3);
      border-top: 1px dashed var(--rule-control);
    }
    .ticket-code .input {
      background: var(--raise);
    }
    .ticket-code .code {
      max-width: 12ch;
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
      letter-spacing: 0.2em;
    }
    .switch {
      justify-self: start;
    }
  `,
})
export class ResumeSheet {
  private readonly session = inject(SessionService);
  protected readonly portfolios = inject(PortfolioContextService);
  /** Offer "See all halts" (the red bar's ticket; the halts page has no need). */
  readonly allHaltsLink = input(false);

  protected readonly phrase = RESUME_CONFIRMATION;
  protected readonly current = signal<Open | null>(null);
  protected readonly isResume = computed(() => (this.current()?.action ?? 'resume') === 'resume');
  protected readonly reason = linkedSignal({
    source: this.current,
    computation: (req) =>
      req && !req.live && (req.action ?? 'resume') === 'resume' ? PAPER_RESUME_REASON : '',
  });
  protected readonly typed = linkedSignal({ source: this.current, computation: () => '' });
  protected readonly tried = linkedSignal({ source: this.current, computation: () => false });
  protected readonly checks = linkedSignal<Open | null, ChecksState>({
    source: this.current,
    computation: () => 'loading',
  });
  protected readonly override = linkedSignal({ source: this.current, computation: () => false });
  protected readonly code = linkedSignal({ source: this.current, computation: () => '' });
  protected readonly useRecovery = linkedSignal({
    source: this.current,
    computation: () => false,
  });
  protected readonly codeError = linkedSignal<Open | null, string | null>({
    source: this.current,
    computation: () => null,
  });
  protected readonly verifying = signal(false);

  /**
   * Real money trades again (a live resume or clear) and the session's code
   * is stale: ask for it on the ticket, not in a second dialog. Paper never
   * asks (PORT3). Read when the sheet opens, so a code accepted on the
   * ticket does not hide the field while it closes.
   */
  protected readonly needsCode = linkedSignal({
    source: this.current,
    computation: (req) =>
      !!req && req.live && this.session.viaSession() && this.session.me()?.mfa_fresh === false,
  });
  protected readonly codeHint = computed(() =>
    this.isResume()
      ? t('Resuming real money needs a fresh code.')
      : t('Clearing real money needs a fresh code.'),
  );

  protected readonly stateKind = computed(() => {
    const state = this.checks();
    return typeof state === 'object' ? 'ready' : state;
  });
  protected readonly checkList = computed(() => {
    const state = this.checks();
    return typeof state === 'object' ? state.checks : [];
  });
  protected readonly failed = computed(
    () => this.isResume() && this.checkList().some((c) => c.passed === false),
  );
  /** A live resume, or any clear, asks for a reason; paper resumes fill it in. */
  protected readonly asksReason = computed(() => {
    const req = this.current();
    return !!req && (req.live || !this.isResume());
  });
  protected readonly codeReady = computed(() => {
    if (!this.needsCode()) return true;
    const code = this.code().trim();
    return this.useRecovery() ? code.length > 0 : code.replace(/\s/g, '').length >= CODE_LENGTH;
  });
  protected readonly canConfirm = computed(() => {
    const req = this.current();
    if (!req) return false;
    if (!this.isResume()) return this.codeReady();
    return (
      (!req.live || typedMatches(this.phrase, this.typed())) &&
      (!this.failed() || this.override()) &&
      this.codeReady()
    );
  });

  protected readonly kind = computed(() =>
    this.isResume()
      ? t('Resume trading')
      : (this.current()?.count ?? 1) > 1
        ? t('Clear halts')
        : t('Clear halt'),
  );
  protected readonly title = computed(() => {
    if (this.isResume()) return t('Resume trading?');
    const n = this.current()?.count ?? 1;
    return n > 1 ? t('Clear {n} halts?', { n }) : t('Clear the halt?');
  });
  protected readonly confirmLabel = computed(() => this.kind());
  protected readonly message = computed(() =>
    this.isResume()
      ? t('Ends Stop trading. Orders go out again from the next trading run.')
      : t('New orders go out again from the next trading run, unless another halt still applies.'),
  );

  open(request: ResumeRequest): Promise<ResumeAnswer | null> {
    this.current()?.resolve(null);
    return new Promise((resolve) => this.current.set({ ...request, resolve }));
  }

  /** The resume checks once read, or 'error' when they could not be. */
  setChecks(state: ChecksState): void {
    if (this.current()) this.checks.set(state);
  }

  protected label(name: string): string {
    return t(CHECK_LABEL[name] ?? name);
  }

  protected spoken(passed: boolean | null | undefined): string {
    return passed === true ? t('Passed') : passed === false ? t('Failed') : t('Unknown');
  }

  protected toggleRecovery(): void {
    this.useRecovery.update((v) => !v);
    this.code.set('');
    this.codeError.set(null);
  }

  /** Six digits in and nothing else missing: send the ticket (F138). */
  protected setCode(value: string): void {
    this.code.set(value);
    this.codeError.set(null);
    const digits = value.replace(/\s/g, '');
    if (!this.useRecovery() && /^\d+$/.test(digits) && digits.length === CODE_LENGTH) {
      const req = this.current();
      const reasonOk = !req?.live || !!this.reason().trim();
      if (this.canConfirm() && reasonOk) void this.answer(true);
    }
  }

  protected async answer(confirmed: boolean): Promise<void> {
    const req = this.current();
    if (!req || this.verifying()) return;
    if (confirmed) {
      this.tried.set(true);
      if (!this.canConfirm() || !this.reason().trim()) return;
      if (this.needsCode() && !(await this.verifyCode())) return;
      if (this.current() !== req) return;
    }
    const reason = this.reason().trim();
    const overrideChecks = this.failed() && this.override();
    this.current.set(null);
    req.resolve(confirmed ? { reason, overrideChecks } : null);
  }

  /** Check the code on the ticket; a wrong one keeps the ticket open with the error. */
  private async verifyCode(): Promise<boolean> {
    const value = this.code().trim();
    this.verifying.set(true);
    try {
      await this.session.verify(
        this.useRecovery() ? { recovery_code: value } : { code: value.replace(/\s/g, '') },
      );
      return true;
    } catch (err) {
      this.codeError.set(errorMessage(err));
      return false;
    } finally {
      this.verifying.set(false);
    }
  }
}
