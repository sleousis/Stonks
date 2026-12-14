import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  afterRenderEffect,
  inject,
  viewChild,
} from '@angular/core';

import { ActionFeedbackService } from '../core/feedback/action-feedback.service';
import { TranslatePipe } from '../core/i18n/translate.pipe';

/**
 * The shell's words for work under way (REQ-UX-PERF-4): a thin moving bar
 * at the top while a page opens, and after 1 s a line that names the action
 * ("Working on it: Save changes"). The line is a manual popover, so it also
 * shows over an open dialog, and takes no room on the page.
 */
@Component({
  selector: 'app-working-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (feedback.opening()) {
      <span class="bar" aria-hidden="true"></span>
    }
    @let what = feedback.saying();
    @let words = what ? ('Working on it: {what}' | t: { what }) : '';
    <p #line class="line" popover="manual" aria-hidden="true">{{ words }}</p>
    <span class="visually-hidden" role="status">{{ words }}</span>
  `,
  styles: `
    .bar {
      position: fixed;
      z-index: var(--z-toast);
      inset: 0 0 auto;
      height: 3px;
      overflow: hidden;
      /* Opens that take no time show nothing; the bar is there within 100 ms. */
      opacity: 0;
      animation: appear 1ms linear 60ms forwards;
    }
    .bar::before {
      content: '';
      position: absolute;
      inset: 0 60% 0 0;
      background: var(--brand);
      animation: slide 1.1s var(--ease-out) infinite;
    }
    @keyframes appear {
      to {
        opacity: 1;
      }
    }
    @keyframes slide {
      from {
        transform: translateX(-100%);
      }
      to {
        transform: translateX(250%);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      .bar::before {
        inset: 0;
        animation: none;
      }
    }
    .line {
      position: fixed;
      inset: calc(var(--header-h, 52px) + var(--space-2)) auto auto 50%;
      max-width: calc(100vw - 2 * var(--space-4));
      margin: 0;
      padding: var(--space-2) var(--space-4);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
      color: var(--ink);
      box-shadow: var(--shadow-overlay);
      font-size: var(--text-md);
      pointer-events: none;
      transform: translateX(-50%);
    }
    .line:not(:popover-open) {
      display: none;
    }
  `,
})
export class WorkingLine {
  protected readonly feedback = inject(ActionFeedbackService);
  private readonly line = viewChild.required<ElementRef<HTMLElement>>('line');

  constructor() {
    afterRenderEffect(() => {
      const el = this.line().nativeElement;
      const show = this.feedback.saying() !== null;
      // Browsers without popovers show the line as a plain fixed box.
      if (typeof el.showPopover !== 'function' || !el.isConnected) return;
      if (el.matches(':popover-open') === show) return;
      if (show) el.showPopover();
      else el.hidePopover();
    });
  }
}
