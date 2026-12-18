import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { BrandMark } from '../../../shared/ui/brand-mark';
import { COPY } from './copy';
import type { Starter } from './models';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

/**
 * An empty chat (spec 9.9, flows "Empty chat"): the rising-line mark, the
 * title, the one-line notice that this is an AI on a local model
 * (CHAT-CONV-7, C-NOTICE-1) and 3 to 4 starters as full-width rows
 * (CHAT-CONV-9). A tap fills the composer and sends. With the model offline
 * the starters are disabled with the reason (C-SEND-5). On the first visit
 * the cobalt band C-FIRST-1 explains approvals, PAPER and LIVE and where
 * figures come from, with Got it (CHAT-STATE-3); its body holds the notice
 * sentence, so the notice is said once.
 */
@Component({
  selector: 'app-empty-chat',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, BrandMark],
  template: `
    <div class="empty">
      @if (firstVisit()) {
        <section class="band first" aria-labelledby="first-title">
          <h2 id="first-title">{{ firstTitle }}</h2>
          <p>{{ firstBody }}</p>
          <p data-copy="C-NOTICE-2">{{ check }}</p>
          <button type="button" class="btn" (click)="dismissFirst.emit()">{{ gotIt }}</button>
        </section>
      }
      <div class="head">
        <app-brand-mark mode="line" [size]="32" />
        <h2 class="title">{{ title }}</h2>
        @if (!firstVisit()) {
          <p class="notice" data-copy="C-NOTICE-1">{{ notice }}</p>
          <p class="notice" data-copy="C-NOTICE-2">{{ check }}</p>
        }
        @if (offerTemporary()) {
          <button
            type="button"
            class="filter-pill temp"
            data-copy="C-TEMP-TOGGLE"
            [attr.aria-pressed]="temporary()"
            [attr.aria-describedby]="temporary() ? 'temp-line' : null"
            (click)="temporaryChange.emit(!temporary())"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <circle
                cx="8"
                cy="8"
                r="6"
                fill="none"
                stroke="currentColor"
                stroke-width="1.4"
                stroke-dasharray="2.4 2"
              />
              <path
                d="M8 5v3.2l2 1.3"
                fill="none"
                stroke="currentColor"
                stroke-width="1.4"
                stroke-linecap="round"
              />
            </svg>
            {{ tempToggle }}
          </button>
          @if (temporary()) {
            <p id="temp-line" class="notice" data-copy="C-TEMP-LINE">{{ tempLine }}</p>
          }
        }
      </div>
      @if (starters().length) {
        <ul class="starters" [attr.aria-label]="'Starter questions' | t">
          @for (s of starters(); track s.id) {
            <li>
              <button
                type="button"
                class="starter"
                [disabled]="!!disabledReason()"
                [attr.aria-describedby]="disabledReason() ? 'starter-reason' : null"
                (click)="pick.emit(starterText(s))"
              >
                {{ starterText(s) }}
              </button>
            </li>
          }
        </ul>
        @if (disabledReason(); as r) {
          <p id="starter-reason" class="reason">{{ r }}</p>
        }
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
    }
    .empty {
      display: grid;
      gap: var(--space-5);
      max-width: 68ch;
      margin: 0 auto;
      padding: var(--space-6) 0 var(--space-4);
    }
    .first {
      display: grid;
      justify-items: start;
      gap: var(--space-2);
      padding: var(--space-4);
    }
    .first h2 {
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
    }
    .first p {
      color: var(--ink);
    }
    .head {
      display: grid;
      justify-items: start;
      gap: var(--space-2);
    }
    .title {
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
      letter-spacing: var(--tracking-section);
    }
    .notice {
      color: var(--ink-2);
    }
    .temp {
      min-height: 44px;
    }
    .temp svg {
      width: 16px;
      height: 16px;
    }
    .starters {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
      border-top: 1px solid var(--rule);
    }
    .starter {
      display: flex;
      align-items: center;
      width: 100%;
      min-height: var(--row-h);
      padding: var(--space-2) var(--space-3);
      border: 0;
      border-bottom: 1px solid var(--rule);
      background: transparent;
      color: var(--ink);
      font: inherit;
      text-align: left;
      cursor: pointer;
      transition: background var(--dur-fast) var(--ease-out);
    }
    .starter:hover:not(:disabled) {
      background: var(--sunk);
    }
    .starter:disabled {
      color: var(--muted);
      cursor: not-allowed;
    }
    .reason {
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
  `,
})
export class EmptyChat {
  readonly starters = input<readonly Starter[]>([]);
  readonly firstVisit = input(false);
  /** C-SEND-5 while the model is offline, else null. */
  readonly disabledReason = input<string | null>(null);
  readonly pick = output<string>();
  readonly dismissFirst = output<void>();
  /** The next chat is temporary (CHAT-PRIV-9): the toggle shows it pressed. */
  readonly temporary = input(false);
  /** Only a chat not made yet can be made temporary. */
  readonly offerTemporary = input(true);
  readonly temporaryChange = output<boolean>();

  protected readonly title = COPY['C-EMPTY-TITLE'];
  protected readonly notice = COPY['C-NOTICE-1'];
  /** The check-figures line lives here, not under every message box (F16). */
  protected readonly check = COPY['C-NOTICE-2'];
  protected readonly firstTitle = COPY['C-FIRST-1-TITLE'];
  protected readonly firstBody = COPY['C-FIRST-1-BODY'];
  protected readonly gotIt = COPY['C-FIRST-1-BUTTON'];
  protected readonly tempToggle = COPY['C-TEMP-TOGGLE'];
  protected readonly tempLine = COPY['C-TEMP-LINE'];

  /**
   * A starter in the console language. The server's starters are English
   * catalogue templates with the person's own names as values (CHAT-CONV-9);
   * the shown text is the one sent, so a Greek desk asks in Greek
   * (REQ-QUAL-I18N-9).
   */
  protected starterText(s: Starter): string {
    return t(s.template || s.text, s.params);
  }
}
