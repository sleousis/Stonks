import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  ViewEncapsulation,
  effect,
  inject,
  input,
  output,
  viewChild,
} from '@angular/core';

import { type SheetHandle, SheetStack } from './sheet-stack';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

let nextId = 0;

/**
 * The assistant's sheet (spec 9.8): from the bottom with a handle and 44 px
 * rows on phones, a 400 px side sheet at the right on tablets and desktops
 * (CHAT-PHONE-16). It is a modal <dialog>, so focus stays inside and
 * Escape closes it; it joins the page's sheet stack so the chat's Escape
 * and the back button close it first, and focus goes back to the trigger.
 *
 *   <app-panel-sheet [open]="open()" title="Tools" (dismiss)="open.set(false)">...</app-panel-sheet>
 */
@Component({
  imports: [TranslatePipe],
  selector: 'app-panel-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  template: `
    <!-- Backdrop click closes; Escape (native dialog) and Close cover keyboards. -->
    <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
    <dialog
      #dialog
      class="panel-sheet"
      [attr.aria-labelledby]="titleId"
      (cancel)="$event.preventDefault(); dismiss.emit()"
      (close)="onNativeClose()"
      (click)="onBackdrop($event)"
    >
      <div class="panel-inner">
        <span class="panel-handle" aria-hidden="true"></span>
        <header class="panel-head">
          <h2 [id]="titleId">{{ title() }}</h2>
          <button type="button" class="btn btn-ghost panel-close" (click)="dismiss.emit()">
            {{ 'Close' | t }}
          </button>
        </header>
        <div class="panel-body">
          <ng-content />
        </div>
      </div>
    </dialog>
  `,
  styles: `
    @use 'breakpoints' as bp;

    app-panel-sheet {
      display: contents;
    }
    app-panel-sheet .panel-sheet {
      position: fixed;
      inset: auto 0 0 0;
      width: 100vw;
      max-width: 100vw;
      max-height: 85dvh;
      margin: 0;
      padding: 0;
      border: 1px solid var(--rule);
      border-bottom: 0;
      border-radius: var(--r-sheet) var(--r-sheet) 0 0;
      background: var(--raise);
      color: var(--ink);
      box-shadow: var(--shadow-overlay);
    }
    app-panel-sheet .panel-sheet[open] {
      animation: panel-up var(--dur-menu) var(--ease-out);
    }
    app-panel-sheet .panel-sheet::backdrop {
      background: var(--scrim);
    }
    app-panel-sheet .panel-inner {
      display: grid;
      grid-template-rows: auto auto 1fr;
      max-height: 85dvh;
      padding-bottom: env(safe-area-inset-bottom);
    }
    app-panel-sheet .panel-handle {
      justify-self: center;
      width: 36px;
      height: 4px;
      margin-top: var(--space-2);
      border-radius: var(--r-pill);
      background: var(--rule-control);
    }
    app-panel-sheet .panel-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      padding: var(--space-2) var(--space-4) var(--space-3);
      border-bottom: 1px solid var(--rule);
    }
    app-panel-sheet .panel-head h2 {
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
      letter-spacing: var(--tracking-section);
      overflow-wrap: anywhere;
    }
    app-panel-sheet .panel-close {
      min-height: var(--touch-min);
    }
    app-panel-sheet .panel-body {
      overflow: auto;
      overscroll-behavior: contain;
      padding: var(--space-4);
    }
    @include bp.from-tablet {
      app-panel-sheet .panel-sheet {
        inset: 0 0 0 auto;
        width: 400px;
        height: 100dvh;
        max-height: 100dvh;
        border: 0;
        border-left: 1px solid var(--rule);
        border-radius: 0;
      }
      app-panel-sheet .panel-sheet[open] {
        animation: panel-in var(--dur-menu) var(--ease-out);
      }
      app-panel-sheet .panel-inner {
        height: 100dvh;
        max-height: 100dvh;
      }
      app-panel-sheet .panel-handle {
        display: none;
      }
      app-panel-sheet .panel-head {
        padding-top: var(--space-4);
      }
      app-panel-sheet .panel-close {
        min-height: var(--control-h);
      }
    }
    @keyframes panel-up {
      from {
        opacity: 0;
        transform: translateY(12px);
      }
    }
    @keyframes panel-in {
      from {
        opacity: 0;
        transform: translateX(12px);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      app-panel-sheet .panel-sheet[open] {
        animation: none;
      }
    }
  `,
})
export class PanelSheet {
  readonly open = input.required<boolean>();
  readonly title = input.required<string>();
  readonly dismiss = output<void>();
  protected readonly titleId = `panel-sheet-${++nextId}`;

  private readonly stack = inject(SheetStack, { optional: true });
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private handle: SheetHandle | null = null;

  constructor() {
    effect(() => {
      const el = this.dialog().nativeElement;
      if (this.open()) {
        if (!el.open) {
          const trigger = (document.activeElement as HTMLElement | null) ?? null;
          try {
            el.showModal?.();
          } catch {
            el.setAttribute('open', '');
          }
          this.handle ??= this.stack?.push({ close: () => this.dismiss.emit(), trigger }) ?? null;
        }
      } else {
        if (el.open) el.close?.();
        el.removeAttribute('open');
        this.handle?.release();
        this.handle = null;
      }
    });
    inject(DestroyRef).onDestroy(() => this.handle?.release());
  }

  protected onNativeClose(): void {
    if (this.open()) this.dismiss.emit();
  }

  /** A tap on the backdrop (the dialog element itself, outside the panel) closes it. */
  protected onBackdrop(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement) this.dismiss.emit();
  }
}
