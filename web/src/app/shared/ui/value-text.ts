import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { MISSING } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** Older helpers wrote "n/a"; read it as empty too, so one mark shows. */
const EMPTY = new Set(['', MISSING, 'n/a']);

/** True for a text with nothing to show: empty, the en dash, or "n/a". */
export function isMissingText(text: string | null | undefined): boolean {
  return text == null || EMPTY.has(text.trim());
}

/**
 * A figure as text, or the console's one empty mark (F115): an en dash the
 * eye reads, with "Not available" (or a given reason) for a screen reader.
 *
 *   <app-value [text]="row.sharpe" />
 *   <app-value [text]="stop" reason="No stop set" />
 */
@Component({
  selector: 'app-value',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (missing()) {
      <span class="mark" aria-hidden="true">–</span
      ><span class="visually-hidden">{{ reason() | t }}</span>
    } @else {
      <ng-container>{{ text() }}</ng-container>
    }`,
  styles: `
    :host {
      display: inline;
    }
    .mark {
      color: var(--muted);
    }
  `,
})
export class ValueText {
  readonly text = input<string | null | undefined>(null);
  /** What a screen reader hears instead of the dash. */
  readonly reason = input(msg('Not available'));
  protected readonly missing = computed(() => isMissingText(this.text()));
}
