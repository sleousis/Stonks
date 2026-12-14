import { ChangeDetectionStrategy, Component } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PageHeader } from '../../shared/ui/page-header';
import { ConstructionPanel } from './construction-panel';
import { EngineBooksPanel } from './engine-books-panel';
import { PortfoliosPanel } from './portfolios-panel';
import { UnprotectedPanel } from './unprotected-panel';

/**
 * Portfolio > Portfolios: every book you hold, its PAPER or LIVE stamp,
 * Rename and New portfolio, the real-money positions with no stop
 * (REQ-EXEC-DOWN-3), and the intraday engine books on them (ADV4). It sat under Profile until F3 moved the road to
 * real money into the Portfolio workspace.
 */
@Component({
  selector: 'app-portfolios-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    PageHeader,
    PortfoliosPanel,
    ConstructionPanel,
    EngineBooksPanel,
    UnprotectedPanel,
  ],
  template: `
    <app-page-header
      [title]="'Portfolios' | t"
      [description]="
        'Each portfolio is its own book of cash and holdings. Paper ones trade pretend money.' | t
      "
    />
    <app-portfolios-panel />
    <app-unprotected-panel />
    <app-construction-panel />
    <app-engine-books-panel />
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class PortfoliosPage {}
