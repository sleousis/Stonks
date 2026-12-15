import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { AwayItemView, WhileAwayView } from '../../../api/generated/types.gen';
import { COPY } from './copy';
import { shortTime } from './message-time';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { personZone } from '../../../core/format/format';

/** One line for one thing that happened while you were away (CHAT-FAIL-25). */
export function returnLine(item: AwayItemView, timeZone: string, locale = 'en-GB'): string {
  const hhmm = shortTime(Date.parse(String(item.at)), timeZone, locale);
  const label = item.label ?? '';
  switch (item.kind) {
    case 'answer_finished':
      return COPY['C-BACK-1'](hhmm);
    case 'answer_failed':
      return COPY['C-BACK-answer-failed'](hhmm);
    case 'draft_expired':
      return COPY['C-BACK-draft-expired'](label, hhmm);
    case 'draft_approved':
      return COPY['C-BACK-draft-approved'](label, hhmm);
    case 'draft_rejected':
      return COPY['C-BACK-draft-rejected'](label, hhmm);
    case 'lab_finished':
      return COPY['C-BACK-lab-finished'](label, hhmm);
    case 'lab_failed':
      return COPY['C-BACK-lab-failed'](label, hhmm);
    case 'halt_opened':
      if (label === 'global') return COPY['C-BACK-halt-all'](hhmm);
      if (label === 'user') return COPY['C-BACK-halt-you'](hhmm);
      return COPY['C-BACK-halt-book'](label, hhmm);
  }
}

/** Every line, oldest first. */
export function returnLines(
  away: WhileAwayView | null,
  timeZone: string,
  locale = 'en-GB',
): string[] {
  return (away?.items ?? []).map((i) => returnLine(i, timeZone, locale));
}

/**
 * Where you left the chat: one muted line per thing that happened while you
 * were away (CHAT-FAIL-25), under a dashed rule. Outside the live regions:
 * the status region already said each of them when it happened.
 */
@Component({
  imports: [TranslatePipe],
  selector: 'app-return-lines',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (lines().length) {
      <section class="back" data-return-lines [attr.aria-label]="'While you were away' | t">
        <p class="rule" aria-hidden="true">
          <span>{{ 'While you were away' | t }}</span>
        </p>
        <ul>
          @for (line of lines(); track $index) {
            <li>{{ line }}</li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .back {
      margin: var(--space-4) 0;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .rule {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      margin: 0 0 var(--space-2);
    }
    .rule::before,
    .rule::after {
      content: '';
      flex: 1;
      border-top: 1px dashed var(--rule);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
      text-align: center;
    }
    li {
      overflow-wrap: anywhere;
    }
    li + li {
      margin-top: var(--space-1);
    }
  `,
})
export class ReturnLines {
  readonly away = input<WhileAwayView | null>(null);
  readonly timeZone = input(personZone());
  protected readonly lines = computed(() => returnLines(this.away(), this.timeZone()));
}
