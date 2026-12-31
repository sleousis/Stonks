import { ChangeDetectionStrategy, Component, computed, signal } from '@angular/core';

import type { GoLiveReport, StatusChangeRequest } from '../../api/models';
import type { TicketLine } from '../../core/confirm/confirm.service';
import { type CheckRow, checkRow } from '../golive-checks';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ModeStamp } from './mode-stamp';
import { Sheet, TypedConfirm, typedMatches } from './sheet';
import { HoldButton } from './sheet-hold-button';
import { StatusPill } from './status-pill';
import { REASON_MIN } from '../../core/confirm/reason';

/** A promotion override needs a reason of at least this many characters (API rule). */
export const OVERRIDE_MIN_REASON = 20;

/** Failed checks listed before the rest fold under "Show all" (m13). */
export const FAILING_SHOWN = 3;

/**
 * Approving as an order ticket (UX-03): strategy, portfolios and broker,
 * with a LIVE stamp for real money, PAPER for a paper broker, and no stamp
 * while the broker is unknown (`live: null`).
 */
/** A portfolio on the approval ticket, with its own stamp and follow mode. */
export interface TicketBook {
  name: string;
  /** The follow mode in words ("Paper", "Approve each trade", "Automatic"). */
  mode: string;
  /** Real money: a brass LIVE stamp. */
  live: boolean;
  /** The live stage, so Broker paper reads BROKER PAPER. */
  stage?: string | null;
  /** A real account Stonks only reads. */
  readOnly?: boolean;
}

export interface StatusChangeTicket {
  /** The ticket's heading, "Approval ticket" by default ("Model swap"). */
  kind?: string;
  lines: readonly TicketLine[];
  live: boolean | null;
  /** The portfolios that will trade it, each stamped PAPER or LIVE (STRAT-GATE-12). */
  books?: readonly TicketBook[];
}

export interface StatusChangeOptions {
  title: string;
  /** What will happen, in plain words. */
  message: string;
  /** The action's verb ("Approve", "Retire"). */
  confirmLabel: string;
  tone?: 'default' | 'danger';
  /** Characters the reason needs (1 = required, 20 for an override). */
  minReason: number;
  /** The longest reason its route takes, 1000 characters by default. */
  maxReason?: number;
  reasonHint?: string;
  /** The trader must type this exact text to enable the confirm button. */
  typedConfirmation?: string;
  /**
   * Confirm by holding the button for about a second instead of typing
   * (gate-passing promotions). Ignored when `typedConfirmation` is set.
   */
  hold?: boolean;
  /** Ask the API to promote past a failing go-live gate. */
  override?: boolean;
  /** The go-live result to show first (promotions). */
  golive?: GoLiveReport | null;
  /** Why the go-live result is missing, e.g. the check failed to load. */
  goliveNote?: string | null;
  /** Show the change as an order ticket (approving). */
  ticket?: StatusChangeTicket | null;
  /** Gets focus back on close, when it is not the focused control any more. */
  returnTo?: HTMLElement | null;
}

interface Open extends StatusChangeOptions {
  resolve: (body: StatusChangeRequest | null) => void;
}

let nextId = 0;

/**
 * Asks for the reason behind a status change (approve, back on trial,
 * retire) and, when approving, shows the ticket and the go-live
 * result first.
 * Pages host one and call `open()`; it resolves to the request body, or
 * `null` when cancelled. Full-screen sheet on phones.
 *
 *   const body = await this.dialog().open({ title: 'Retire x?', minReason: 1, ... });
 *   if (body) await api.retire(id, body);
 */
@Component({
  selector: 'app-status-change-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, ModeStamp, Sheet, TypedConfirm, HoldButton, TranslatePipe],
  template: `
    <app-sheet
      [open]="!!current()"
      [wide]="true"
      [labelledBy]="id + '-title'"
      [describedBy]="id + '-message'"
      [returnTo]="current()?.returnTo ?? null"
      (dismiss)="answer(false)"
    >
      @if (current(); as req) {
        <form class="sheet-form" (submit)="$event.preventDefault(); answer(true)">
          <h2 [id]="id + '-title'">{{ req.title | t }}</h2>
          @if (req.ticket; as t) {
            <div
              class="ticket"
              [class.live]="t.live === true"
              [attr.aria-label]="t.kind ?? 'Approval ticket' | t"
              role="group"
            >
              <p class="ticket-head">
                <span class="ticket-kind">{{ t.kind ?? 'Approval ticket' | t }}</span>
                @if (t.live !== null) {
                  <app-mode-stamp [live]="t.live" />
                }
              </p>
              <dl class="ticket-lines">
                @for (line of t.lines; track line.label) {
                  <div>
                    <dt>{{ line.label | t }}</dt>
                    <dd class="num">{{ line.value }}</dd>
                  </div>
                }
              </dl>
              @if (t.books?.length) {
                <p class="ticket-books-head">{{ 'Portfolios that will trade it' | t }}</p>
                <ul class="ticket-books">
                  @for (b of t.books; track $index) {
                    <li>
                      <app-mode-stamp
                        size="sm"
                        [live]="b.live"
                        [stage]="b.stage"
                        [readOnly]="b.readOnly ?? false"
                      />
                      <span class="book-name">{{ b.name }}</span>
                      <span class="book-mode">{{ b.mode }}</span>
                    </li>
                  }
                </ul>
              }
            </div>
          }
          <p [id]="id + '-message'" class="sheet-message">{{ req.message | t }}</p>

          @if (req.golive; as g) {
            <div class="golive" [class.failed]="!g.passed" role="status">
              <p class="golive-head">
                <app-status-pill
                  [status]="g.passed ? 'pass' : 'fail'"
                  [label]="g.passed ? ('Approval check passed' | t) : ('Approval check failed' | t)"
                />
                <span class="golive-count">
                  @if (g.passed) {
                    {{ 'All {count} checks passed.' | t: { count: g.checks.length } }}
                  } @else {
                    {{
                      '{failed} of {count} checks failed.'
                        | t: { failed: failing().length, count: g.checks.length }
                    }}
                  }
                </span>
              </p>
              @if (failing().length) {
                <!-- A short list first, so the reason and the confirm button
                     stay in view (m13); the rest fold under "Show all". -->
                <ul class="failing" [attr.aria-label]="'Failing approval checks' | t">
                  @for (c of failingFirst(); track c.name) {
                    <li>
                      <span class="check-label">{{ c.label | t }}</span>
                      <span class="check-detail">{{ c.detail | t }}</span>
                    </li>
                  }
                </ul>
                @if (failingRest().length) {
                  <details class="more-checks">
                    <summary>
                      {{ 'Show all {count} failed checks' | t: { count: failing().length } }}
                    </summary>
                    <ul class="failing" [attr.aria-label]="'More failing approval checks' | t">
                      @for (c of failingRest(); track c.name) {
                        <li>
                          <span class="check-label">{{ c.label | t }}</span>
                          <span class="check-detail">{{ c.detail | t }}</span>
                        </li>
                      }
                    </ul>
                  </details>
                }
              }
            </div>
          } @else if (req.goliveNote) {
            <p class="note">{{ req.goliveNote | t }}</p>
          }

          <div class="field">
            <label [for]="id + '-reason'">
              {{ req.override ? ('Why override the gate?' | t) : ('Reason' | t) }}
            </label>
            <textarea
              class="input reason"
              rows="3"
              [attr.maxlength]="req.maxReason ?? 1000"
              [id]="id + '-reason'"
              [attr.aria-describedby]="id + '-reason-hint'"
              [attr.aria-invalid]="showReasonError()"
              [value]="reason()"
              (input)="reason.set($any($event.target).value)"
            ></textarea>
            <span
              class="hint"
              [id]="id + '-reason-hint'"
              [class.error]="showReasonError()"
              aria-live="polite"
            >
              {{ reasonHint() }}
            </span>
          </div>

          @if (req.typedConfirmation) {
            <app-typed-confirm
              [inputId]="id + '-typed'"
              [phrase]="req.typedConfirmation"
              [(value)]="typed"
            />
          }

          <div class="sheet-actions">
            <button type="button" class="btn" (click)="answer(false)">{{ 'Cancel' | t }}</button>
            @if (holdMode()) {
              <app-hold-button
                [label]="req.confirmLabel | t"
                [tone]="req.tone ?? 'default'"
                [disabled]="!canConfirm()"
                (confirmed)="answer(true, true)"
              />
            } @else {
              <button
                type="submit"
                class="btn"
                [class.btn-danger]="req.tone === 'danger'"
                [class.btn-primary]="req.tone !== 'danger'"
                [disabled]="!canConfirm()"
              >
                {{ req.confirmLabel | t }}
              </button>
            }
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    .note {
      color: var(--ink-2);
    }
    .ticket-books-head {
      margin-top: var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .ticket-books {
      display: grid;
      gap: var(--space-1);
      margin: var(--space-1) 0 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-sm);
    }
    .ticket-books li {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      min-width: 0;
    }
    .book-name {
      min-width: 0;
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .book-mode {
      color: var(--muted);
    }
    .golive {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3);
      border-left: 3px solid var(--up);
      border-radius: var(--radius-sm);
      background: var(--up-soft);
    }
    .golive.failed {
      border-left-color: var(--down);
      background: var(--down-soft);
    }
    .golive-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      font-size: var(--text-sm);
    }
    .failing {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-sm);
    }
    .failing li {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .check-label {
      font-weight: var(--weight-semibold);
    }
    .more-checks summary {
      display: flex;
      align-items: center;
      min-height: var(--touch-min);
      cursor: pointer;
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .check-detail {
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .reason {
      min-height: 5rem;
      resize: vertical;
      font: inherit;
    }
    .hint.error {
      color: var(--down);
    }
  `,
})
export class StatusChangeDialog {
  protected readonly id = `status-change-${nextId++}`;

  protected readonly current = signal<Open | null>(null);
  protected readonly reason = signal('');
  protected readonly typed = signal('');
  private readonly tried = signal(false);

  protected readonly failing = computed<CheckRow[]>(() => {
    const g = this.current()?.golive;
    return g ? g.checks.filter((c) => !c.passed).map((c) => checkRow(c, g.strategy_id)) : [];
  });
  protected readonly failingFirst = computed(() => this.failing().slice(0, FAILING_SHOWN));
  protected readonly failingRest = computed(() => this.failing().slice(FAILING_SHOWN));

  private readonly reasonLength = computed(() => this.reason().trim().length);
  private readonly reasonOk = computed(
    () => this.reasonLength() >= (this.current()?.minReason ?? 1),
  );
  protected readonly showReasonError = computed(() => this.tried() && !this.reasonOk());

  protected readonly reasonHint = computed(() => {
    const req = this.current();
    if (!req) return '';
    const min = req.minReason;
    if (min > REASON_MIN) {
      const left = Math.max(0, min - this.reasonLength());
      return left
        ? t('At least {min} characters, {left} more to go. It is kept in the audit history.', {
            min,
            left,
          })
        : t('Kept in the audit history with your override.');
    }
    if (this.showReasonError()) {
      return min > 1
        ? t('Say why in a few words (at least {min} characters).', { min })
        : t('Enter a reason to continue.');
    }
    return req.reasonHint
      ? t(req.reasonHint)
      : t('Kept in the status history so others can see why.');
  });

  protected readonly canConfirm = computed(() => {
    const req = this.current();
    if (!req) return false;
    return typedMatches(req.typedConfirmation, this.typed()) && this.reasonOk();
  });

  /** Hold to confirm, unless the trader must type something. */
  protected readonly holdMode = computed(() => {
    const req = this.current();
    return !!req?.hold && !req.typedConfirmation;
  });

  /** Resolves to the request body, or `null` when the trader cancels. */
  open(options: StatusChangeOptions): Promise<StatusChangeRequest | null> {
    this.current()?.resolve(null);
    this.reason.set('');
    this.typed.set('');
    this.tried.set(false);
    return new Promise((resolve) => {
      this.current.set({
        ...options,
        resolve: (body) => {
          this.current.set(null);
          resolve(body);
        },
      });
    });
  }

  protected answer(confirmed: boolean, fromHold = false): void {
    const req = this.current();
    if (!req) return;
    if (!confirmed) {
      req.resolve(null);
      return;
    }
    this.tried.set(true);
    // Enter in a field submits the form: in hold mode only the hold confirms.
    if (!this.canConfirm() || (this.holdMode() && !fromHold)) return;
    req.resolve({ reason: this.reason().trim(), override: !!req.override });
  }
}
