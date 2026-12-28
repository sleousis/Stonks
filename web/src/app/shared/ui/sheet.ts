import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  ViewEncapsulation,
  effect,
  inject,
  input,
  model,
  output,
  computed,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import { t } from '../../core/i18n/translate';
import { FocusReturn } from './focus-return';
import { KeptPage } from './kept-page';

/**
 * The modal sheet every confirmation uses: a `<dialog>` that is a centred
 * card on larger screens and a full-screen sheet on phones, with the actions
 * pinned to the bottom. The host renders its form inside and keeps the
 * state; the sheet only opens, closes and reports Escape.
 *
 *   <app-sheet [open]="!!req()" labelledBy="x-title" describedBy="x-message" (dismiss)="no()">
 *     <form class="sheet-form">
 *       <h2 id="x-title">…</h2> <p id="x-message" class="sheet-message">…</p>
 *       <div class="sheet-actions">…</div>
 *     </form>
 *   </app-sheet>
 *
 * Styles are not encapsulated so they reach the projected form; every
 * selector is scoped under `app-sheet`.
 */
@Component({
  selector: 'app-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  // Keys bubble from the dialog to the host: Tab wraps inside the sheet.
  host: { '(keydown)': 'trapTab($event)' },
  template: `
    <dialog
      #dialog
      class="sheet"
      [class.sheet-wide]="wide()"
      [class.sheet-docked]="docked()"
      [attr.aria-labelledby]="labelledBy()"
      [attr.aria-describedby]="describedBy()"
      (cancel)="$event.preventDefault(); dismiss.emit()"
      (close)="onNativeClose()"
    >
      <ng-content />
    </dialog>
  `,
  styles: `
    @use 'breakpoints' as bp;

    app-sheet {
      display: contents;
    }
    app-sheet .sheet {
      width: min(460px, calc(100vw - 32px));
      max-height: calc(100dvh - 32px);
      padding: 0;
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
      color: var(--ink);
      box-shadow: var(--shadow-overlay);
    }
    app-sheet .sheet[open] {
      animation: menu-in var(--dur-menu) var(--ease-out);
    }
    app-sheet .sheet.sheet-wide {
      width: min(520px, calc(100vw - 32px));
    }
    app-sheet .sheet::backdrop {
      background: var(--scrim);
    }
    app-sheet .sheet-form {
      display: grid;
      gap: var(--space-4);
      padding: var(--space-5);
    }
    app-sheet .sheet-form h2 {
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
      overflow-wrap: anywhere;
    }
    app-sheet .sheet-message {
      color: var(--ink-2);
    }
    app-sheet .sheet-points {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding-left: var(--space-5);
      overflow-wrap: anywhere;
    }
    app-sheet .sheet-actions {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: var(--space-2);
    }
    @include bp.phone {
      app-sheet .sheet,
      app-sheet .sheet.sheet-wide {
        width: 100vw;
        max-width: 100vw;
        /* A page that follows the keyboard (KeyboardViewport) sets --kb-inset:
           the sheet ends above the keyboard and scrolls on its own. */
        height: calc(100dvh - var(--kb-inset, 0px));
        max-height: calc(100dvh - var(--kb-inset, 0px));
        margin: 0;
        border: 0;
        border-radius: 0;
      }
      app-sheet .sheet-form {
        min-height: 100%;
        align-content: start;
        padding: calc(var(--space-5) + env(safe-area-inset-top)) var(--space-4)
          calc(var(--space-4) + env(safe-area-inset-bottom));
      }
      /* One short question: only as tall as it needs, on the bottom edge. */
      app-sheet .sheet.sheet-docked {
        height: fit-content;
        margin-top: auto;
        border-top: 1px solid var(--rule);
        border-radius: var(--r-sheet) var(--r-sheet) 0 0;
      }
      app-sheet .sheet.sheet-docked .sheet-form {
        padding-top: var(--space-5);
      }
      app-sheet .sheet-actions {
        margin-top: auto;
        flex-direction: column-reverse;
      }
      app-sheet .sheet-actions > * {
        width: 100%;
      }
    }
  `,
})
export class Sheet {
  readonly open = input.required<boolean>();
  readonly labelledBy = input<string | null>(null);
  readonly describedBy = input<string | null>(null);
  /** A wider card on larger screens (forms with more than one field). */
  readonly wide = input(false);
  /**
   * Phones: a bottom sheet as tall as its content instead of the full
   * screen, for one short question with what it is about still in sight.
   */
  readonly docked = input(false);
  /**
   * The control that gets focus back on close, when it lost focus before the
   * sheet opened (a button switched off while its data loaded).
   */
  readonly returnTo = input<HTMLElement | null>(null);
  /** Escape was pressed; the host decides what that means. */
  readonly dismiss = output<void>();

  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  /** Bumped when the browser closes the dialog on its own. */
  private readonly nativeCloses = signal(0);
  private readonly focusReturn = inject(FocusReturn);
  /** The page this sheet belongs to; none for the shell's own sheets. */
  private readonly page = inject(KeptPage, { optional: true });
  private readonly away = computed(() => this.page?.away() ?? false);
  /** Closed only because its page is out of sight: the host still wants it open. */
  private parked = false;
  /** The control focused before the sheet opened; it gets focus back on close. */
  private opener: HTMLElement | null = null;

  constructor() {
    effect(() => {
      const el = this.dialog().nativeElement;
      this.nativeCloses();
      const open = this.open();
      if (open && this.away()) {
        // An open modal dialog makes the rest of the screen inert, even while
        // its page is hidden: Stop trading and the menu must keep working.
        if (el.open) el.close();
        this.parked = true;
      } else if (open) {
        if (!el.open) {
          if (!this.parked) {
            this.opener = untracked(this.returnTo) ?? this.focusReturn.opener(el) ?? this.opener;
          }
          el.showModal?.();
        }
        this.parked = false;
      } else {
        this.parked = false;
        if (!el.open) return;
        el.close();
        this.focusReturn.restore(this.opener);
        this.opener = null;
      }
    });
  }

  /**
   * Tab and Shift+Tab wrap inside the open sheet, so keyboard focus never
   * leaves a money or safety sheet for the browser's own controls
   * (REQ-UX-A11Y-11).
   */
  protected trapTab(event: KeyboardEvent): void {
    if (event.key !== 'Tab') return;
    const el = this.dialog().nativeElement;
    const focusable = [
      ...el.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    ].filter((node) => !node.closest('[hidden], [inert]') && tabStop(node));
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const active = el.ownerDocument.activeElement;
    if (event.shiftKey && (active === first || !el.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || !el.contains(active))) {
      event.preventDefault();
      first.focus();
    }
  }

  /**
   * The browser closed the dialog itself: a second Escape or back gesture
   * cannot be cancelled. Report it, and open again if the host still wants
   * the sheet (a request under way), so its state and the screen agree and
   * the next open is not a no-op.
   */
  protected onNativeClose(): void {
    if (!this.open() || this.away()) return;
    if (!this.dialog().nativeElement.open) {
      this.dismiss.emit();
      this.nativeCloses.update((n) => n + 1);
    }
  }
}

/**
 * Whether Tab can land on `node`: a radio button is one stop per group,
 * the checked one (or the first when none is checked).
 */
function tabStop(node: HTMLElement): boolean {
  if (!(node instanceof HTMLInputElement) || node.type !== 'radio' || !node.name) return true;
  if (node.checked) return true;
  const group = [
    ...(node.form ?? node.ownerDocument).querySelectorAll<HTMLInputElement>(
      `input[type="radio"][name="${CSS.escape(node.name)}"]`,
    ),
  ];
  return !group.some((r) => r.checked) && group[0] === node;
}

/**
 * "Type <phrase> to confirm": the field a sheet shows for actions that must
 * not happen by accident (real ticks, overrides). `matches` tells the host
 * when the confirm button may be enabled.
 *
 *   <app-typed-confirm inputId="x-typed" [phrase]="req.typedConfirmation" [(value)]="typed" />
 */
@Component({
  selector: 'app-typed-confirm',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="field">
      <label [for]="inputId()">
        {{ around()[0] }}<strong class="typed-phrase">{{ phrase() }}</strong
        >{{ around()[1] }}
      </label>
      <input
        class="input"
        autocomplete="off"
        autocapitalize="off"
        spellcheck="false"
        [id]="inputId()"
        [value]="value()"
        (input)="value.set($any($event.target).value)"
      />
    </div>
  `,
  styles: `
    :host {
      display: block;
    }
    .typed-phrase {
      font-weight: var(--weight-bold);
      user-select: all;
      overflow-wrap: anywhere;
    }
  `,
})
export class TypedConfirm {
  readonly phrase = input.required<string>();
  readonly inputId = input.required<string>();
  readonly value = model('');
  /** The words before and after the phrase, in the console language. */
  protected readonly around = computed(() => {
    const [before = '', after = ''] = t('Type {phrase} to confirm').split('{phrase}');
    return [before, after] as const;
  });
}

/** True when `typed` is the phrase (surrounding spaces ignored), or no phrase is asked. */
export function typedMatches(phrase: string | null | undefined, typed: string): boolean {
  return !phrase || typed.trim() === phrase;
}
