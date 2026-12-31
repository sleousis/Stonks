import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import { BusyButton } from '../../../../shared/ui/busy-button';
import type { Interrupt, QuestionPayload } from '../../../../api/assistant-events';
import { COPY } from '../copy';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { msg, t } from '../../../../core/i18n/translate';

const SECRET_FIELD = /pass|secret|token|code|otp|pin|key|iban/i;

/** The question the server asks itself when a read names no portfolio (CHAT-TOOL-7). */
const WHICH_PORTFOLIO = msg('Which portfolio?');

export type QuestionAnswer =
  | { decision: 'accept'; answer: Record<string, unknown> }
  | { decision: 'decline' }
  | { decision: 'cancel' };

/**
 * A structured question when the model needs a choice it cannot guess
 * (CHAT-TOOL-6): chips (44 px on touch) or a small form, with Accept, Decline
 * and Cancel. Never a secret field (CHAT-TOOL-8): such fields are not drawn.
 */
@Component({
  imports: [BusyButton, TranslatePipe],
  selector: 'app-question-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section
      class="card"
      role="group"
      [attr.aria-labelledby]="'q-' + interrupt().id"
      tabindex="-1"
      data-card
    >
      <p class="prompt" [id]="'q-' + interrupt().id" dir="auto">{{ prompt() }}</p>
      @if (payload().kind === 'choices') {
        <div class="chips">
          @for (c of payload().choices ?? []; track c.id) {
            <button
              type="button"
              class="chip"
              [attr.aria-pressed]="picked() === c.id"
              (click)="picked.set(c.id)"
            >
              <span>{{ c.label }}</span>
              @if (c.detail) {
                <span class="detail">{{ c.detail }}</span>
              }
            </button>
          }
        </div>
      } @else {
        <form class="form" (submit)="$event.preventDefault(); accept()">
          @for (f of fields(); track f.id) {
            <div class="field">
              <label [for]="'q-' + interrupt().id + '-' + f.id">{{ f.label }}</label>
              @if (f.type === 'select') {
                <select
                  [id]="'q-' + interrupt().id + '-' + f.id"
                  [name]="f.id"
                  (change)="set(f.id, $any($event.target).value)"
                >
                  <option value=""></option>
                  @for (o of f.options ?? []; track o) {
                    <option [value]="o">{{ o }}</option>
                  }
                </select>
              } @else {
                <input
                  [id]="'q-' + interrupt().id + '-' + f.id"
                  [type]="f.type === 'number' ? 'number' : 'text'"
                  [name]="f.id"
                  [required]="f.required"
                  autocomplete="off"
                  (input)="set(f.id, $any($event.target).value)"
                />
              }
            </div>
          }
        </form>
      }
      @if (expired()) {
        <p class="note">{{ waiting }}</p>
      }
      <div class="actions">
        <button
          type="button"
          class="btn"
          [disabled]="!canAccept()"
          [appBusy]="busy()"
          (click)="accept()"
        >
          {{ 'Accept' | t }}
        </button>
        <button
          type="button"
          class="btn"
          [appBusy]="busy()"
          (click)="answer.emit({ decision: 'decline' })"
        >
          {{ 'Decline' | t }}
        </button>
        <button
          type="button"
          class="btn"
          [appBusy]="busy()"
          (click)="answer.emit({ decision: 'cancel' })"
        >
          {{ 'Cancel' | t }}
        </button>
      </div>
    </section>
  `,
  styles: `
    .card {
      margin: var(--space-3) 0;
      padding: var(--space-4);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
    }
    .card:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .prompt {
      margin: 0 0 var(--space-3);
      font-weight: var(--weight-label);
      overflow-wrap: anywhere;
    }
    .chips {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .chip {
      display: inline-flex;
      flex-direction: column;
      align-items: flex-start;
      min-height: 36px;
      padding: var(--space-1) var(--space-3);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      background: transparent;
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    .chip[aria-pressed='true'] {
      background: var(--ink);
      color: var(--bg);
    }
    .detail {
      font-size: var(--text-xs);
      opacity: 0.8;
    }
    .form {
      display: grid;
      gap: var(--space-3);
    }
    .field {
      display: grid;
      gap: var(--space-1);
      font-size: var(--text-sm);
    }
    input,
    select {
      min-height: var(--input-h, 40px);
      padding: 0 var(--space-3);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
    }
    .note {
      margin: var(--space-2) 0 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .actions {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: var(--space-2);
      margin-top: var(--space-3);
    }
    .btn {
      min-height: 36px;
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      cursor: pointer;
    }
    .btn:disabled {
      opacity: 0.5;
      border-style: dashed;
    }
    .btn:focus-visible,
    .chip:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .btn,
      .chip,
      input,
      select {
        min-height: var(--touch-min);
        font-size: var(--text-lg);
      }
    }
  `,
})
export class QuestionCard {
  readonly interrupt = input.required<Interrupt>();
  readonly now = input(0);
  readonly busy = input(false);
  readonly answer = output<QuestionAnswer>();

  protected readonly waiting = COPY['C-STAT-8'];
  protected readonly picked = signal<string | null>(null);
  private readonly values = signal<Record<string, string>>({});
  protected readonly payload = computed(() => this.interrupt().payload as QuestionPayload);
  protected readonly prompt = computed(() => {
    const { prompt, listing } = this.payload();
    if (listing?.company)
      return t('{name} trades in more than one place. Which listing do you mean?', {
        name: listing.company,
      });
    return prompt === WHICH_PORTFOLIO ? t(WHICH_PORTFOLIO) : prompt;
  });
  protected readonly fields = computed(() =>
    (this.payload().fields ?? []).filter(
      (f) => !SECRET_FIELD.test(f.id) && !SECRET_FIELD.test(f.label),
    ),
  );
  protected readonly expired = computed(() => this.now() > this.interrupt().expiresAt);
  protected readonly canAccept = computed(() => {
    if (this.payload().kind === 'choices') return this.picked() !== null;
    const v = this.values();
    return this.fields().every((f) => !f.required || (v[f.id] ?? '').trim() !== '');
  });

  protected set(id: string, value: string): void {
    this.values.update((v) => ({ ...v, [id]: value }));
  }

  accept(): void {
    if (!this.canAccept()) return;
    const answer: Record<string, unknown> =
      this.payload().kind === 'choices' ? { choice: this.picked() } : { ...this.values() };
    this.answer.emit({ decision: 'accept', answer });
  }
}
