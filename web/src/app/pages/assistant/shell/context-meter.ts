import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { COPY, copy } from './copy';

/**
 * How much of the model's memory this chat uses (CHAT-MEM-5, CHAT-A11Y-19):
 * "Context 62%" as text in mono, named "Context 62% used". From 50% it
 * turns amber (warn orange, never brass) and offers Summarize and continue
 * (C-MEM-1). Shape as well as colour: a dashed edge from 50%, a solid
 * thick edge from 80%, so forced colours keep the step (CHAT-A11Y-17).
 */
@Component({
  selector: 'app-context-meter',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="meter" [attr.data-level]="level()">
      <span class="label num" role="img" [attr.aria-label]="name()">{{ text() }}</span>
      <span class="track" aria-hidden="true"
        ><span class="fill" [style.transform]="'scaleX(' + pct() / 100 + ')'"></span
      ></span>
    </span>
    @if (level() !== 'ok' && showAction()) {
      <span class="long">
        <span>{{ long }}</span>
        <button
          type="button"
          class="btn btn-compact"
          [disabled]="summarizing()"
          [attr.aria-busy]="summarizing()"
          (click)="summarize.emit()"
        >
          {{ action }}
        </button>
      </span>
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .meter {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      min-height: 28px;
      padding: 0 10px;
      border: 1px solid var(--rule);
      border-radius: var(--r-pill);
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .meter[data-level='warn'] {
      border-style: dashed;
      border-color: var(--warn);
      color: var(--warn);
    }
    .meter[data-level='high'] {
      border: 2px solid var(--warn);
      color: var(--warn);
    }
    .track {
      position: relative;
      width: 28px;
      height: 3px;
      overflow: hidden;
      border-radius: 2px;
      background: var(--sunk);
    }
    .fill {
      position: absolute;
      inset: 0;
      background: currentColor;
      transform-origin: left;
    }
    .long {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    @media (forced-colors: active) {
      .fill {
        background: CanvasText;
      }
    }
  `,
})
export class ContextMeter {
  /** 0 to 100. */
  readonly percent = input.required<number>();
  readonly showAction = input(true);
  readonly summarizing = input(false);
  readonly summarize = output<void>();

  protected readonly long = COPY['C-MEM-1'];
  protected readonly action = COPY['C-MEM-1-BUTTON'];
  protected readonly pct = computed(() => Math.max(0, Math.min(100, Math.round(this.percent()))));
  protected readonly text = computed(() => copy.context(this.pct()));
  protected readonly name = computed(() => copy.contextName(this.pct()));
  protected readonly level = computed(() =>
    this.pct() >= 80 ? 'high' : this.pct() >= 50 ? 'warn' : 'ok',
  );
}
