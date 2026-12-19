import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import type { BlockState } from './flow-model';

/**
 * A block's one state as a word and a shape, never colour alone
 * (REQ-FLOW-START-4): Ready a filled dot, Needs setup an open ring, Not used
 * a dashed ring, Check this a triangle, Failed a cross, Off a bar. Check
 * this is amber and a triangle, so it never looks like Failed.
 */
@Component({
  selector: 'app-block-state',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[attr.data-state]': 'state()' },
  template: `
    <svg class="glyph" viewBox="0 0 12 12" aria-hidden="true">
      @switch (state()) {
        @case ('ready') {
          <circle cx="6" cy="6" r="3.5" class="fill" />
        }
        @case ('needs_setup') {
          <circle cx="6" cy="6" r="4" class="line" />
        }
        @case ('not_used') {
          <circle cx="6" cy="6" r="4" class="line dashed" />
        }
        @case ('check_this') {
          <path d="M6 1.5 10.8 10H1.2Z" class="line" />
        }
        @case ('failed') {
          <path d="m2.5 2.5 7 7m0-7-7 7" class="line" />
        }
        @case ('updating') {
          <circle cx="6" cy="6" r="4" class="line dotted" />
        }
        @default {
          <path d="M2 6h8" class="line" />
        }
      }
    </svg>
    <span class="word">{{ label() }}</span>
  `,
  styles: `
    :host {
      --tone: var(--muted);
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
      color: var(--tone);
      white-space: nowrap;
    }
    :host([data-state='ready']) {
      --tone: var(--up);
    }
    :host([data-state='needs_setup']) {
      --tone: var(--accent);
    }
    :host([data-state='check_this']) {
      --tone: var(--warn);
    }
    :host([data-state='failed']) {
      --tone: var(--down);
    }
    .glyph {
      width: 12px;
      height: 12px;
      flex: none;
    }
    .fill {
      fill: currentColor;
    }
    .line {
      fill: none;
      stroke: currentColor;
      stroke-width: 1.5;
      stroke-linejoin: round;
      stroke-linecap: round;
    }
    .dashed {
      stroke-dasharray: 2.2 1.8;
    }
    .dotted {
      stroke-dasharray: 0.8 2;
    }
    .word {
      color: var(--ink-2);
    }
    :host([data-state='ready']) .word {
      color: var(--muted);
    }
  `,
})
export class BlockStateMark {
  readonly state = input.required<BlockState>();
  readonly label = input.required<string>();
}
