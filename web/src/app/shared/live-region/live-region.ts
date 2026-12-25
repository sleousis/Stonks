import { ChangeDetectionStrategy, Component, Injectable, inject, signal } from '@angular/core';

/** Added to repeated words so the region's text changes and is read again. */
const NO_BREAK_SPACE = String.fromCharCode(0xa0);

/** How urgently a screen reader reads a message: after what it says now, or at once. */
export type Politeness = 'polite' | 'assertive';

/**
 * The console's one pair of live regions (REQ-QUAL-A11Y-6, REQ-UX-A11Y-12).
 *
 * Live figures (fills on the tape, a halt, the market's phase) are never
 * live regions themselves: a refresh or a ticking clock would read the whole
 * block again and again. Their owners call `say` only when a state changes,
 * once, and the outlet in the shell reads it out. A halt is assertive, the
 * rest polite.
 */
@Injectable({ providedIn: 'root' })
export class LiveRegion {
  private readonly texts = {
    polite: signal(''),
    assertive: signal(''),
  };
  readonly polite = this.texts.polite.asReadonly();
  readonly assertive = this.texts.assertive.asReadonly();

  /**
   * Says `text` once. The same words twice in a row are still read: the
   * second carries a no-break space, so the region's content changes.
   */
  say(text: string, how: Politeness = 'polite'): void {
    const words = text.trim();
    if (!words) return;
    const region = this.texts[how];
    region.set(region() === words ? words + NO_BREAK_SPACE : words);
  }
}

/**
 * The regions themselves, mounted once in the shell. Visually hidden, and
 * present from the first paint so a screen reader is already watching them
 * when the first message arrives.
 */
@Component({
  selector: 'app-live-region',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="visually-hidden" role="status" aria-live="polite" aria-atomic="true">
      {{ live.polite() }}
    </div>
    <div class="visually-hidden" aria-live="assertive" aria-atomic="true">
      {{ live.assertive() }}
    </div>
  `,
})
export class LiveRegionOutlet {
  protected readonly live = inject(LiveRegion);
}

/**
 * The keys in `after` that `before` did not hold. A null `before` is the
 * first reading: it sets the baseline and is never news, so a page that
 * loads with ten fills says nothing, and a fill that lands later is said.
 */
export function newKeys(before: ReadonlySet<string> | null, after: readonly string[]): string[] {
  if (before === null) return [];
  return after.filter((k) => !before.has(k));
}
