import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DISCLAIMERS, type DisclaimerKind } from './disclaimer-copy';

/**
 * One quiet line from the compliance copy deck. The shell shows `advice`
 * under every page, unless the route opts out with `data: { disclaimer: false }`
 * (pages with no strategy, signal or result on them). A view with a
 * strategy's trial results adds `paper` next to them.
 *
 *   <app-disclaimer />
 *   <app-disclaimer kind="paper" />
 */
@Component({
  selector: 'app-disclaimer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `<p role="note">{{ words[kind()] | t }}</p>`,
  styles: `
    :host {
      display: block;
    }
    p {
      max-width: var(--measure);
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
      text-wrap: pretty;
    }
  `,
})
export class Disclaimer {
  readonly kind = input<DisclaimerKind>('advice');
  protected readonly words = DISCLAIMERS;
}
