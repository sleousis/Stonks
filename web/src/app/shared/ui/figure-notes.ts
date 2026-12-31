import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { formatDate } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** Says what is old when a converted figure rests on an old exchange rate. */
export const STALE_RATE = msg(
  'An exchange rate behind these figures was more than a week old, so they can be off.',
);
/** Says what is old when a portfolio's own figures rest on an old run or price. */
export const STALE_FIGURES = msg(
  'The last trading run, broker sync or price behind these figures is more than one trading day old.',
);

/**
 * The figure above leaves something out (REQ-BOOKS-ST-2): a "Partial" tag and
 * one sentence with the count and the reason. The same marker on every books
 * page, so a partial figure always looks the same.
 *
 *   @if (y.unconverted > 0) { <app-left-out-note [text]="..." /> }
 */
@Component({
  selector: 'app-left-out-note',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <p role="note">
      <strong>{{ 'Partial' | t }}</strong> <span>{{ text() }}</span>
    </p>
  `,
  styles: `
    :host {
      display: block;
    }
    p {
      max-width: var(--measure);
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    strong {
      display: inline-block;
      margin-right: var(--space-1);
      padding: 0 var(--space-2);
      border: 1px solid color-mix(in srgb, var(--warn) 45%, transparent);
      border-radius: var(--r-tag);
      background: var(--warn-soft);
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class LeftOutNote {
  /** The translated sentence: how many are left out, and why. */
  readonly text = input.required<string>();
}

/**
 * The figure above rests on an old input (REQ-BOOKS-ST-3): "As of 4 Dec 2026"
 * in the warning tone, then what is old. The server says which day, so the
 * limit lives in one place.
 */
@Component({
  selector: 'app-stale-note',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <p role="status">
      <strong>{{ 'As of {day}' | t: { day: date() } }}</strong> <span>{{ text() }}</span>
    </p>
  `,
  styles: `
    :host {
      display: block;
    }
    p {
      max-width: var(--measure);
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    strong {
      color: var(--warn);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class StaleNote {
  /** The day of the old input (YYYY-MM-DD). */
  readonly day = input.required<string>();
  /** The translated sentence that says what is old. */
  readonly text = input.required<string>();
  protected readonly date = computed(() => formatDate(this.day()));
}

/**
 * A write that failed, said beside the button that sent it (REQ-BOOKS-ST-5):
 * the server's own sentence. What was typed stays in the form. Send the
 * request with `SILENT_HEADERS`, or the toast says it a second time.
 */
@Component({
  selector: 'app-write-error',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (message(); as m) {
      <p class="callout" data-tone="error" role="alert">{{ m }}</p>
    }
  `,
  styles: `
    :host {
      display: contents;
    }
    p {
      margin: 0;
      padding: var(--space-2) var(--space-3);
      overflow-wrap: anywhere;
    }
  `,
})
export class WriteError {
  readonly message = input.required<string | null>();
}
