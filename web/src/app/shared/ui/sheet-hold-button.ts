import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { TypedConfirm } from './sheet';

/** How long the button must be held, in milliseconds. */
export const HOLD_MS = 1000;
/** How long a first press through a screen reader stays armed. */
export const ARM_MS = 5000;

let nextId = 0;

/**
 * A confirm button that must be held for about a second: press and hold
 * with a mouse or finger, or hold Enter or Space. A fill shows the progress
 * and letting go early cancels.
 *
 * Accessible fallback: a screen reader activates a button with a plain click
 * and no press, so such a click arms the button ("Press again to confirm")
 * and a second one within a few seconds confirms.
 *
 * For people who cannot hold at all (WCAG 2.5.1, REQ-UX-SAFE-8), "Type
 * instead" opens a field below: type the action's name and one tap confirms.
 *
 *   <app-hold-button label="Go live" [disabled]="!ok()" (confirmed)="send()" />
 */
@Component({
  selector: 'app-hold-button',
  imports: [TranslatePipe, TypedConfirm],
  changeDetection: ChangeDetectionStrategy.OnPush,
  // Enter in the typed field confirms, and never submits a form around it.
  host: { '(keydown.enter)': 'onTypedEnter($event)' },
  template: `
    <button
      type="button"
      class="btn hold"
      [class.btn-primary]="tone() !== 'danger'"
      [class.btn-danger]="tone() === 'danger'"
      [class.holding]="holding()"
      [style.--hold-ms]="holdMs() + 'ms'"
      [disabled]="disabled()"
      [attr.aria-describedby]="hintId"
      (pointerdown)="onPointerDown($event)"
      (pointerup)="release()"
      (pointerleave)="release()"
      (pointercancel)="release()"
      (contextmenu)="$event.preventDefault()"
      (keydown)="onKeyDown($event)"
      (keyup)="onKeyUp($event)"
      (click)="onClick($event)"
    >
      <span class="fill" aria-hidden="true"></span>
      <span class="text">{{ text() }}</span>
    </button>
    <span class="visually-hidden" [id]="hintId">
      {{
        'Press and hold for one second, or hold Enter or Space. With a screen reader, press twice.'
          | t
      }}
    </span>
    <span class="visually-hidden" aria-live="polite">{{
      armed() ? ('Press again to confirm' | t) : ''
    }}</span>
    <button
      type="button"
      class="btn btn-ghost btn-compact cant-hold"
      [attr.aria-expanded]="typing()"
      [attr.aria-controls]="typedId"
      (click)="toggleTyping()"
    >
      {{ "Can't hold? Type instead" | t }}
    </button>
    @if (typing()) {
      <div class="typed" [id]="typedId">
        <app-typed-confirm [inputId]="typedId + '-field'" [phrase]="phrase()" [(value)]="typed" />
        <button
          type="button"
          class="btn typed-submit"
          [class.btn-primary]="tone() !== 'danger'"
          [class.btn-danger]="tone() === 'danger'"
          [disabled]="!typedOk()"
          (click)="submitTyped()"
        >
          {{ label() | t }}
        </button>
      </div>
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      flex-direction: column;
      align-items: stretch;
      gap: var(--space-1);
    }
    .cant-hold {
      align-self: center;
    }
    .typed {
      display: flex;
      flex-direction: column;
      gap: var(--space-2);
    }
    .hold {
      position: relative;
      overflow: hidden;
      width: 100%;
      touch-action: none;
      user-select: none;
      -webkit-user-select: none;
      -webkit-touch-callout: none;
    }
    .fill {
      position: absolute;
      inset: 0;
      background: currentColor;
      opacity: 0.22;
      transform: scaleX(0);
      transform-origin: left center;
    }
    .holding .fill {
      transform: scaleX(1);
      transition: transform var(--hold-ms) linear;
    }
    .text {
      position: relative;
    }
  `,
})
export class HoldButton {
  /** The action's verb ("Go live"). */
  readonly label = input.required<string>();
  readonly tone = input<'default' | 'danger'>('default');
  readonly disabled = input(false);
  readonly holdMs = input(HOLD_MS);
  readonly confirmed = output<void>();

  private readonly uid = nextId++;
  protected readonly hintId = `hold-hint-${this.uid}`;
  protected readonly typedId = `hold-typed-${this.uid}`;
  /** The typed path is open. */
  protected readonly typing = signal(false);
  protected readonly typed = signal('');
  /** What to type: the action's name as the button shows it. */
  protected readonly phrase = computed(() => t(this.label()));
  protected readonly typedOk = computed(
    () => !this.disabled() && sameWords(this.typed(), this.phrase()),
  );
  protected readonly holding = signal(false);
  protected readonly armed = signal(false);
  private readonly heldTooShort = signal(false);

  private holdTimer: ReturnType<typeof setTimeout> | null = null;
  private armTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly text = computed(() => {
    if (this.holding()) return t('Keep holding…');
    if (this.armed()) return t('Press again to confirm');
    if (this.heldTooShort()) return t('Hold a little longer');
    return t('Hold to {action}', { action: t(this.label()).toLowerCase() });
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      this.clearHold();
      this.disarm();
    });
  }

  protected onPointerDown(event: PointerEvent): void {
    if (this.disabled() || event.button !== 0) return;
    this.start();
  }

  protected onKeyDown(event: KeyboardEvent): void {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    // No synthetic click: the hold decides.
    event.preventDefault();
    if (event.repeat || this.disabled()) return;
    this.start();
  }

  protected onKeyUp(event: KeyboardEvent): void {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    this.release();
  }

  protected release(): void {
    if (!this.holding()) return;
    this.clearHold();
    this.heldTooShort.set(true);
  }

  protected onClick(event: MouseEvent): void {
    // A mouse or touch click (detail >= 1) follows a press: the hold decides.
    // Keys never click (their default is prevented). What is left is a click
    // with no press, from assistive technology: two of them confirm.
    if (this.disabled() || event.detail !== 0) return;
    if (this.armed()) {
      this.disarm();
      this.confirmed.emit();
      return;
    }
    this.armed.set(true);
    this.armTimer = setTimeout(() => this.disarm(), ARM_MS);
  }

  protected toggleTyping(): void {
    this.typing.update((open) => !open);
    this.typed.set('');
  }

  protected onTypedEnter(event: Event): void {
    const field = event.target as HTMLElement | null;
    if (field?.id !== `${this.typedId}-field`) return;
    event.preventDefault();
    this.submitTyped();
  }

  protected submitTyped(): void {
    if (!this.typedOk()) return;
    this.typing.set(false);
    this.typed.set('');
    this.confirmed.emit();
  }

  private start(): void {
    this.clearHold();
    this.disarm();
    this.heldTooShort.set(false);
    this.holding.set(true);
    this.holdTimer = setTimeout(() => {
      this.holdTimer = null;
      this.holding.set(false);
      this.heldTooShort.set(false);
      this.confirmed.emit();
    }, this.holdMs());
  }

  private clearHold(): void {
    if (this.holdTimer) clearTimeout(this.holdTimer);
    this.holdTimer = null;
    this.holding.set(false);
  }

  private disarm(): void {
    if (this.armTimer) clearTimeout(this.armTimer);
    this.armTimer = null;
    this.armed.set(false);
  }
}

/** The same words, ignoring case and spaces around and between them. */
function sameWords(typed: string, phrase: string): boolean {
  const norm = (s: string) => s.trim().replace(/\s+/g, ' ').toLocaleLowerCase();
  return norm(phrase) !== '' && norm(typed) === norm(phrase);
}
