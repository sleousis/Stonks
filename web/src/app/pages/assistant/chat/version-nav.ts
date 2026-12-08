import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { VersionInfo } from './chat-state';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

let nextId = 0;

/**
 * "< 1/2 >" under an edited message or a regenerated answer (CHAT-QUEUE-6,
 * CHAT-MSG-5, CHAT-A11Y-12): switches the active branch. While a turn runs the
 * arrows stay focusable, say why and do not switch (CHAT-QUEUE-15). A group,
 * not a nav landmark, so a long chat does not list dozens of landmarks.
 */
@Component({
  imports: [TranslatePipe],
  selector: 'app-version-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (info().count > 1) {
      <div
        class="nav"
        role="group"
        [attr.aria-label]="label()"
        [attr.data-version-of]="info().messageId"
      >
        <button
          type="button"
          class="step"
          data-step="prev"
          [attr.aria-label]="'Previous version' | t"
          [disabled]="info().index <= 1"
          [attr.aria-disabled]="disabled() ? 'true' : null"
          [attr.aria-describedby]="disabled() ? whyId : null"
          (click)="go(-1)"
        >
          <span aria-hidden="true">&lsaquo;</span>
        </button>
        <span class="pos num" aria-hidden="true">{{ info().index }}/{{ info().count }}</span>
        <button
          type="button"
          class="step"
          data-step="next"
          [attr.aria-label]="'Next version' | t"
          [disabled]="info().index >= info().count"
          [attr.aria-disabled]="disabled() ? 'true' : null"
          [attr.aria-describedby]="disabled() ? whyId : null"
          (click)="go(1)"
        >
          <span aria-hidden="true">&rsaquo;</span>
        </button>
        <span class="visually-hidden" [id]="whyId">{{ why }}</span>
      </div>
    }
  `,
  styles: `
    .nav {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .num {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
    .step {
      display: inline-grid;
      place-items: center;
      width: 28px;
      height: 28px;
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    .step:disabled,
    .step[aria-disabled='true'] {
      opacity: 0.4;
      cursor: default;
    }
    .step:hover:not(:disabled) {
      background: var(--hover);
    }
    .step:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .step {
        width: var(--touch-min);
        height: var(--touch-min);
      }
    }
  `,
})
export class VersionNav {
  readonly info = input.required<VersionInfo>();
  readonly disabled = input(false);
  /** The sibling message id to make active. */
  readonly switchTo = output<number>();
  /** An arrow was pressed while a turn runs (the owner shows C-EDIT-3). */
  readonly blocked = output<void>();
  protected readonly whyId = `vn-why-${++nextId}`;
  protected readonly why = COPY['C-EDIT-3'];
  protected readonly label = computed(() => COPY['C-EDIT-2'](this.info().index, this.info().count));

  protected go(step: number): void {
    if (this.disabled()) {
      this.blocked.emit();
      return;
    }
    const i = this.info();
    const target = i.siblingIds[i.index - 1 + step];
    if (target !== undefined) this.switchTo.emit(target);
  }
}
