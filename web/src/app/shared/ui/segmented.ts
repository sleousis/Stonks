import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  model,
} from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** Labels up to this long (1W, 3M, All) fit five to a phone row. */
const SHORT_LABEL = 4;

export interface SegmentOption<T extends string = string> {
  value: T;
  label: string;
}

/**
 * One choice out of a few, shown side by side (UX-60). A radio group: the
 * picked option is the only one in the tab order, the arrow keys move and
 * pick (wrapping), Home and End jump to the ends. 44px tall on phones and
 * touch screens.
 *
 *   <app-segmented label="Group costs" [options]="groupings" [(value)]="grouping" />
 *
 * The track is sunk and the picked option a raised chip in accent.
 * `emphasis="strong"` fills the picked option with ink, for a chart range
 * and for choices that must not be misread (Buy or Sell on an order ticket).
 *
 * On phones, more than three options form an equal two-column grid (a last
 * odd option takes the whole row), so no option is left alone on a line.
 * Short labels (a chart range: 1W, 1M, 3M, 1Y, All) stay on one row.
 */
@Component({
  selector: 'app-segmented',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div
      class="segmented"
      role="radiogroup"
      [attr.aria-label]="label() | t"
      [attr.aria-invalid]="problemId() ? 'true' : null"
      [attr.aria-describedby]="problemId()"
      [attr.data-emphasis]="emphasis()"
      [attr.data-many]="wraps() ? '' : null"
    >
      @for (o of options(); track o.value; let i = $index) {
        <button
          type="button"
          role="radio"
          class="segment"
          [attr.aria-checked]="o.value === value()"
          [tabIndex]="i === focusIndex() ? 0 : -1"
          (click)="pick(i)"
          (keydown)="onKey($event, i)"
        >
          {{ translate() ? (o.label | t) : o.label }}
        </button>
      }
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: inline-block;
      min-width: 0;
      max-width: 100%;
    }
    .segmented {
      display: flex;
      flex-wrap: wrap;
      gap: 2px;
      padding: 3px;
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    .segment {
      flex: 1 1 auto;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 30px;
      padding: 0 var(--space-3);
      border: 1px solid transparent;
      border-radius: var(--r-tag);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
      white-space: nowrap;
      cursor: pointer;
      transition:
        background-color var(--dur-fast) var(--ease-out),
        color var(--dur-fast) var(--ease-out);
    }
    .segment:hover {
      color: var(--ink);
    }
    /* Subtle: the picked option is a raised chip with an accent line. */
    .segment[aria-checked='true'] {
      border-color: var(--accent-line);
      background: var(--raise);
      color: var(--accent);
    }
    /* Strong: the picked option is filled with ink (a range, Buy or Sell, M13). */
    .segmented[data-emphasis='strong'] .segment[aria-checked='true'] {
      border-color: var(--ink);
      background: var(--ink);
      color: var(--bg);
    }
    .segment:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @include bp.phone {
      :host {
        display: block;
      }
      .segment {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
      .segmented[data-many] {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      .segmented[data-many] .segment:last-child:nth-child(odd) {
        grid-column: 1 / -1;
      }
      .segmented[data-many] .segment {
        white-space: normal;
      }
    }
    @include bp.coarse {
      .segment {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
    }
  `,
})
export class Segmented<T extends string = string> {
  /** The group's accessible name ("Group by", "Show"). */
  readonly label = input.required<string>();
  /** The id of the message that says why the pick is refused, while there is one. */
  readonly problemId = input<string | null>(null);
  readonly options = input.required<readonly SegmentOption<T>[]>();
  /** Off for labels that stay as written in every language (language names). */
  readonly translate = input(true);
  readonly value = model.required<T>();
  /** `subtle` (default): a raised chip. `strong`: a solid block. */
  readonly emphasis = input<'subtle' | 'strong'>('subtle');

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  /** On phones: a two-column grid for four or more options, unless every label is short. */
  protected readonly wraps = computed(() => {
    const opts = this.options();
    return opts.length > 3 && opts.some((o) => o.label.length > SHORT_LABEL);
  });

  /** The picked option takes the tab stop; the first one when none is picked. */
  protected readonly focusIndex = computed(() =>
    Math.max(
      0,
      this.options().findIndex((o) => o.value === this.value()),
    ),
  );

  protected pick(index: number): void {
    const option = this.options()[index];
    if (option) this.value.set(option.value);
  }

  protected onKey(event: KeyboardEvent, index: number): void {
    const count = this.options().length;
    let next: number;
    switch (event.key) {
      case 'ArrowRight':
      case 'ArrowDown':
        next = (index + 1) % count;
        break;
      case 'ArrowLeft':
      case 'ArrowUp':
        next = (index - 1 + count) % count;
        break;
      case 'Home':
        next = 0;
        break;
      case 'End':
        next = count - 1;
        break;
      default:
        return;
    }
    event.preventDefault();
    this.pick(next);
    this.host.nativeElement.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus();
  }
}
