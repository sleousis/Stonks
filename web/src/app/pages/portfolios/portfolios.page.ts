import { ChangeDetectionStrategy, Component } from '@angular/core';

import { PageHeader } from '../../shared/ui/page-header';
import { PortfoliosPanel } from './portfolios-panel';

/**
 * Portfolio > Portfolios: every book you hold, its PAPER or LIVE stamp,
 * Rename and New portfolio. It sat under Profile until F3 moved the road to
 * real money into the Portfolio workspace.
 */
@Component({
  selector: 'app-portfolios-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageHeader, PortfoliosPanel],
  template: `
    <app-page-header
      title="Portfolios"
      description="Each portfolio is its own book of cash and holdings. Paper ones trade pretend money."
    />
    <app-portfolios-panel />
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class PortfoliosPage {}
