import { ChangeDetectionStrategy, Component, input, signal } from '@angular/core';

import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/**
 * Marks where older messages stop being sent to the model (CHAT-MEM-7), with
 * Show for the summary that replaced them (CHAT-MEM-6, CHAT-A11Y-8).
 */
@Component({
  imports: [TranslatePipe],
  selector: 'app-history-divider',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="divider" role="separator" [attr.aria-label]="text()">
      <span class="text">{{ text() }}</span>
      @if (summary()) {
        <button
          type="button"
          class="show"
          [attr.aria-expanded]="open()"
          (click)="open.set(!open())"
        >
          {{ open() ? ('Hide' | t) : ('Show' | t) }}
        </button>
      }
    </div>
    @if (open() && summary()) {
      <p class="summary">{{ summary() }}</p>
    }
  `,
  styles: `
    :host {
      display: block;
      margin: var(--space-4) 0;
    }
    .divider {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .divider::before,
    .divider::after {
      content: '';
      flex: 1;
      border-top: 1px dashed var(--rule);
    }
    .text {
      text-align: center;
    }
    .show {
      min-height: 32px;
      padding: 0 var(--space-2);
      border: 0;
      background: transparent;
      color: var(--accent);
      font: inherit;
      cursor: pointer;
    }
    .show:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .show {
        min-height: var(--touch-min);
      }
    }
    .summary {
      margin: var(--space-2) 0 0;
      padding: var(--space-3) var(--space-4);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      color: var(--ink-2);
      font-size: var(--text-sm);
      white-space: pre-wrap;
    }
  `,
})
export class HistoryDivider {
  /** The summary text when older messages were summarized, else null. */
  readonly summary = input<string | null>(null);
  protected readonly open = signal(false);
  protected text(): string {
    return this.summary() ? COPY['C-MEM-2'] : COPY['C-MEM-2-plain'];
  }
}
