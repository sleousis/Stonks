import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/** One run of a sentence: words that may wrap, or a figure that stays whole. */
export interface TextRun {
  text: string;
  whole: boolean;
}

/** Longer than this (an id, a link), a run has to wrap or it leaves the screen. */
const LONGEST_FIGURE = 18;

/**
 * Split a sentence at its figures: "About $1,200.00 on 2026-12-31" keeps the
 * price and the date whole and lets the words wrap around them.
 */
export function textRuns(text: string): TextRun[] {
  const runs: TextRun[] = [];
  // Only spaces a line may break at: a no-break space sits inside a price ("1.200,00 €").
  for (const part of text.split(/([ \t\r\n]+)/)) {
    if (!part) continue;
    const whole = /\d/.test(part) && part.length <= LONGEST_FIGURE;
    const last = runs.at(-1);
    if (last && !last.whole && !whole) last.text += part;
    else runs.push({ text: part, whole });
  }
  return runs;
}

/**
 * Text with figures in it, such as a ticket line or the period of a return:
 * it wraps on a narrow screen, and no price, date or quantity in it breaks in
 * two (WCAG 1.4.10).
 *
 *   <app-whole-figures [text]="line.value" />
 */
@Component({
  selector: 'app-whole-figures',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@for (run of runs(); track $index) {
    <span [class.whole]="run.whole" [textContent]="run.text"></span>
  }`,
})
export class WholeFigures {
  readonly text = input.required<string>();
  protected readonly runs = computed(() => textRuns(this.text()));
}
