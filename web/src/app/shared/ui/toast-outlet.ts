import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  afterRenderEffect,
  inject,
  viewChild,
} from '@angular/core';

import { Router } from '@angular/router';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';
import { type Toast, ToastService } from '../../core/notify/toast.service';

/**
 * Renders ToastService notifications. Mounted once, in the shell.
 *
 * - The container is a manual popover, so it sits in the browser's top
 *   layer: a toast raised while a modal dialog is open shows above it and
 *   stays clickable. It is raised again whenever a toast arrives.
 * - No `aria-live` on the container: each toast is its own live region
 *   (`role="alert"` for errors, `role="status"` otherwise), so nothing is
 *   read twice.
 * - Hover or focus pauses a toast's countdown; errors stay until dismissed.
 * - One optional action per toast ("Undo", "View halts", F137) sits beside
 *   the message; using it closes the toast.
 */
@Component({
  selector: 'app-toast-outlet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PrivateTextPipe],
  template: `
    <section #layer class="toasts" popover="manual" [attr.aria-label]="'Messages' | t">
      @for (t of toasts.toasts(); track t.id) {
        <div
          class="toast"
          [attr.data-tone]="t.tone"
          [attr.role]="t.tone === 'error' ? 'alert' : 'status'"
          (mouseenter)="toasts.pause(t.id, 'hover')"
          (mouseleave)="toasts.resume(t.id, 'hover')"
          (focusin)="toasts.pause(t.id, 'focus')"
          (focusout)="focusLeft($event, t.id)"
        >
          <span class="mark" aria-hidden="true">
            @switch (t.tone) {
              @case ('success') {
                <svg viewBox="0 0 16 16" width="16" height="16">
                  <path d="m4 8.5 2.5 2.5L12 5.5" />
                </svg>
              }
              @case ('error') {
                <svg viewBox="0 0 16 16" width="16" height="16">
                  <path d="M8 4.5v4.5M8 11.2v.3" />
                </svg>
              }
              @default {
                <svg viewBox="0 0 16 16" width="16" height="16">
                  <path d="M8 7.2v4.3M8 4.6v.3" />
                </svg>
              }
            }
          </span>
          <div class="body">
            @if (t.title) {
              <p class="title">{{ t.title | t | privateText }}</p>
            }
            <p class="message">{{ t.message | t | privateText }}</p>
            @if (t.action; as a) {
              <button type="button" class="btn btn-compact action" (click)="act(t)">
                {{ a.label | t }}
              </button>
            }
          </div>
          <button
            type="button"
            class="btn btn-ghost btn-icon close"
            [attr.aria-label]="'Dismiss notification' | t"
            (click)="toasts.dismiss(t.id)"
          >
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.6" />
            </svg>
          </button>
        </div>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;

    .toasts {
      /* Undo the popover defaults (centred box with a border). */
      inset: auto;
      margin: 0;
      padding: 0;
      border: 0;
      background: transparent;
      color: inherit;
      overflow: visible;
      position: fixed;
      z-index: var(--z-toast);
      left: var(--space-6);
      bottom: calc(var(--space-6) + env(safe-area-inset-bottom));
      display: grid;
      gap: var(--space-2);
      width: min(380px, calc(100vw - 32px));
      pointer-events: none;
    }
    /* Browsers without popover support drop this rule (unknown selector)
       and show the layer as a plain fixed box. */
    .toasts:not(:popover-open) {
      display: none;
    }
    @include bp.phone {
      /* Above the bottom nav. */
      .toasts {
        left: var(--space-4);
        right: var(--space-4);
        bottom: calc(var(--bottom-nav-h) + var(--space-3) + env(safe-area-inset-bottom));
        width: auto;
      }
    }
    .toast {
      display: flex;
      align-items: flex-start;
      gap: var(--space-2);
      padding: var(--space-3) var(--space-2) var(--space-3) var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
      box-shadow: var(--shadow-overlay);
      pointer-events: auto;
      animation: rise var(--dur) var(--ease-out);
    }
    /* The tone is a leading mark in a soft disc, never a bar down one side. */
    .mark {
      display: grid;
      flex: none;
      place-items: center;
      width: 22px;
      height: 22px;
      border-radius: 50%;
      background: var(--accent-soft);
      color: var(--accent);
    }
    .mark svg {
      fill: none;
      stroke: currentColor;
      stroke-width: 1.8;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .toast[data-tone='success'] .mark {
      background: var(--up-soft);
      color: var(--up);
    }
    .toast[data-tone='error'] {
      border-color: color-mix(in srgb, var(--down) 45%, var(--rule));
    }
    .toast[data-tone='error'] .mark {
      background: var(--down-soft);
      color: var(--down);
    }
    .action {
      margin-top: var(--space-2);
    }
    .body {
      flex: 1;
      min-width: 0;
    }
    .title {
      font-weight: var(--weight-semibold);
    }
    .message {
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .close {
      flex: none;
    }
    /* Motion only, no fade: the text is at full contrast from the first
       frame, for readers and for axe scans alike. */
    @keyframes rise {
      from {
        transform: translateY(8px);
      }
    }
  `,
})
export class ToastOutlet {
  protected readonly toasts = inject(ToastService);
  private readonly router = inject(Router);
  private readonly layer = viewChild.required<ElementRef<HTMLElement>>('layer');
  private shown = false;
  private count = 0;

  constructor() {
    afterRenderEffect(() => {
      const count = this.toasts.toasts().length;
      const el = this.layer().nativeElement;
      const grew = count > this.count;
      this.count = count;
      if (typeof el.showPopover !== 'function') return;
      if (count === 0) {
        if (this.shown) el.hidePopover();
        this.shown = false;
        return;
      }
      // Re-open to move above a dialog opened since, unless the trader is
      // inside a toast (hiding would drop their focus).
      if (this.shown && grew && !el.contains(document.activeElement)) {
        el.hidePopover();
        this.shown = false;
      }
      if (!this.shown) {
        el.showPopover();
        this.shown = true;
      }
    });
  }

  /** Use the toast's action: open its page or run it, and close the toast. */
  protected act(t: Toast): void {
    const action = t.action;
    this.toasts.dismiss(t.id);
    if (!action) return;
    if (action.link) void this.router.navigateByUrl(action.link);
    else void action.run?.();
  }

  protected focusLeft(event: FocusEvent, id: number): void {
    const toast = event.currentTarget as HTMLElement;
    if (toast.contains(event.relatedTarget as Node | null)) return;
    this.toasts.resume(id, 'focus');
  }
}
