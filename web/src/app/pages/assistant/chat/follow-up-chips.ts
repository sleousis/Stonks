import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { FollowUp } from '../../../api/assistant-events';
import { msg, t } from '../../../core/i18n/translate';
import type { ChatMessage } from './chat-state';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/**
 * The follow-up catalogue the server picks from (src/stonks/assistant/follow_ups.py).
 * Marked here so every text has its Greek (REQ-QUAL-I18N-9). A Python test keeps
 * the two lists in step.
 */
export const FOLLOW_UP_TEXTS: readonly string[] = [
  msg('Show the data behind this.'),
  msg('Where does each figure here come from?'),
  msg('What could make this answer wrong?'),
  msg('Which figures here are estimates?'),
  msg('How fresh are the prices used here?'),
  msg('What did you leave out of this answer?'),
  msg('What drove the change in this portfolio?'),
  msg('How concentrated is this portfolio?'),
  msg('How does this portfolio compare with its benchmark?'),
  msg('How has this moved over the last year?'),
  msg('How does this compare with the wider market?'),
  msg('How has this strategy done since it started?'),
  msg('Which checks did this strategy pass or fail?'),
  msg('Which survival tests did this run pass or fail?'),
  msg('How sensitive is this result to its settings?'),
  msg('Which of my limits is closest to being hit?'),
  msg('What caused this stop?'),
  msg('Which of my alerts fired this week?'),
  msg('What did trading costs take from my results this month?'),
  msg('Explain the payoff of this structure in plain words.'),
  msg('Explain each rule of this strategy in plain words.'),
  msg('Explain this in simpler words.'),
  msg('What are the main risks here?'),
  msg('What would change this picture?'),
];

let nextId = 0;

/** What a message must show for its chips to count (kept small, so tests need no whole message). */
type Answer = Pick<ChatMessage, 'key' | 'role' | 'streaming' | 'ending' | 'followUps'>;

/**
 * The answer whose chips show: the newest message, once it is a finished
 * answer and nothing runs. The transcript and the message box both ask here,
 * so Tab never takes a chip that is not on screen (CHAT-KEY-8).
 */
export function chipsAnswer<T extends Answer>(messages: readonly T[], running: boolean): T | null {
  if (running) return null;
  const last = messages.at(-1);
  return last?.role === 'assistant' && !last.streaming && last.ending === 'answered' ? last : null;
}

/** The first chip on screen, in the desk's language, or null (CHAT-KEY-8). */
export function firstChipText(messages: readonly Answer[], running: boolean): string | null {
  const first = shownChips(chipsAnswer(messages, running)?.followUps ?? [])[0];
  return first ? t(first.text) : null;
}

/** At most three chips, the checking prompt first (CHAT-CONV-17). */
export function shownChips(items: readonly FollowUp[]): FollowUp[] {
  const checks = items.filter((i) => i.kind === 'check');
  const topics = items.filter((i) => i.kind !== 'check');
  return [...checks.slice(0, 1), ...topics].slice(0, 3);
}

/**
 * Follow-up chips under the newest answer (CHAT-CONV-17): up to three short
 * questions, the first a checking prompt. A tap puts the text in the
 * composer in the desk's language and never sends. The person reads it,
 * changes it if they like, and sends it themselves. The server never offers
 * a chip twice in one chat and none proposes a trade.
 */
@Component({
  selector: 'app-follow-up-chips',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (chips().length) {
      <ul class="chips" [attr.aria-label]="'Follow-up questions' | t">
        @for (c of chips(); track c.text) {
          <li>
            <button
              type="button"
              class="chip"
              [attr.data-kind]="c.kind"
              [attr.aria-describedby]="hintId"
              (click)="pick.emit(label(c))"
            >
              @if (c.kind === 'check') {
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <circle
                    cx="7"
                    cy="7"
                    r="4.25"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.5"
                  />
                  <path
                    d="M10.2 10.2 13.5 13.5"
                    stroke="currentColor"
                    stroke-width="1.5"
                    stroke-linecap="round"
                  />
                </svg>
              }
              <span>{{ label(c) }}</span>
            </button>
          </li>
        }
      </ul>
      <p class="visually-hidden" [id]="hintId">
        {{ 'A tap puts the question in the message box. Nothing is sent.' | t }}
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .chips {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin: var(--space-3) 0 0;
      padding: 0;
      list-style: none;
    }
    .chip {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      max-width: 100%;
      min-height: 32px;
      padding: var(--space-1) var(--space-3);
      border: 1px solid var(--rule-strong);
      border-radius: var(--radius-pill);
      background: transparent;
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      text-align: left;
      cursor: pointer;
      transition:
        background var(--dur-fast) var(--ease-out),
        border-color var(--dur-fast) var(--ease-out);
    }
    .chip span {
      overflow-wrap: anywhere;
    }
    .chip svg {
      flex: none;
      width: 14px;
      height: 14px;
      color: var(--ink-2);
    }
    .chip:hover {
      background: var(--sunk);
      border-color: var(--ink-2);
    }
    .chip:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .chip {
        min-height: 44px;
      }
    }
    @media (forced-colors: active) {
      .chip {
        border-color: ButtonText;
      }
    }
  `,
})
export class FollowUpChips {
  readonly items = input<readonly FollowUp[]>([]);
  /** The chip's text in the desk's language, for the composer. */
  readonly pick = output<string>();

  protected readonly chips = computed(() => shownChips(this.items()));
  protected readonly hintId = `follow-up-hint-${++nextId}`;

  protected label(c: FollowUp): string {
    return t(c.text);
  }
}
