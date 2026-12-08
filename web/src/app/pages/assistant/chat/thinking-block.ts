import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { t } from '../../../core/i18n/translate';

/**
 * The model's reasoning as one disclosure row, "Thinking, 12 s", collapsed by
 * default (CHAT-STREAM-7, CHAT-A11Y-8).
 */
@Component({
  selector: 'app-thinking-block',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="row" [attr.aria-expanded]="open()" (click)="open.set(!open())">
      <span class="chev" aria-hidden="true">{{ open() ? '▾' : '▸' }}</span>
      <span>{{ label() }}</span>
    </button>
    @if (open()) {
      <div class="body" dir="auto">{{ text() }}</div>
    }
  `,
  styles: `
    :host {
      display: block;
      margin-bottom: var(--space-2);
    }
    .row {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 32px;
      padding: 0 var(--space-2) 0 0;
      border: 0;
      background: transparent;
      color: var(--muted);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    .row:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .row {
        min-height: var(--touch-min);
      }
    }
    .chev {
      width: 1em;
      font-size: var(--text-xs);
    }
    .body {
      margin: var(--space-1) 0 var(--space-2);
      padding: var(--space-3);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      color: var(--ink-2);
      font-size: var(--text-sm);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      max-height: 40vh;
      overflow-y: auto;
    }
  `,
})
export class ThinkingBlock {
  readonly text = input.required<string>();
  readonly startedAt = input.required<number>();
  readonly endedAt = input<number | null>(null);
  readonly now = input(0);
  protected readonly open = signal(false);
  protected readonly label = computed(() => {
    const end = this.endedAt() ?? this.now();
    const s = Math.max(0, Math.round((end - this.startedAt()) / 1000));
    return t('Thinking, {s} s', { s });
  });
}
