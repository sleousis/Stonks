import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const WORDS = {
  research: msg('Research only, nothing trades.'),
  simulated: msg('Simulated research on past prices, nothing trades.'),
} as const;

/**
 * The one line that marks a research surface (ADV-XC-4, LAB-UI-4): options
 * research, forecasts, generated chains and every lab or backtest result.
 * Muted ink, never brass, and never a PAPER or LIVE stamp: no money moves.
 *
 *   <app-research-only />
 *   <app-research-only kind="simulated" />
 */
@Component({
  selector: 'app-research-only',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `<p class="research-only" role="note">{{ words[kind()] | t }}</p>`,
  styles: `
    :host {
      display: block;
    }
    .research-only {
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class ResearchOnly {
  /** `research` for tools, `simulated` for lab and backtest results. */
  readonly kind = input<keyof typeof WORDS>('research');
  protected readonly words = WORDS;
}
