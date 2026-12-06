import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { VersionInfo } from './chat-state';
import { COPY } from './copy';

/**
 * "< 1/2 >" under an edited message (CHAT-QUEUE-6, CHAT-A11Y-12): switches
 * the active branch. Disabled while a turn runs.
 */
@Component({
  selector: 'app-version-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (info().count > 1) {
      <nav class="nav" [attr.aria-label]="label()">
        <button
          type="button"
          class="step"
          aria-label="Previous version"
          [disabled]="disabled() || info().index <= 1"
          (click)="go(-1)"
        >
          <span aria-hidden="true">&lsaquo;</span>
        </button>
        <span class="pos num" aria-hidden="true">{{ info().index }}/{{ info().count }}</span>
        <button
          type="button"
          class="step"
          aria-label="Next version"
          [disabled]="disabled() || info().index >= info().count"
          (click)="go(1)"
        >
          <span aria-hidden="true">&rsaquo;</span>
        </button>
      </nav>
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
    .step:disabled {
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
  protected readonly label = computed(() => COPY['C-EDIT-2'](this.info().index, this.info().count));

  protected go(step: number): void {
    const i = this.info();
    const target = i.siblingIds[i.index - 1 + step];
    if (target !== undefined) this.switchTo.emit(target);
  }
}
