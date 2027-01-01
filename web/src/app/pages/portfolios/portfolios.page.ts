import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ChangeHistory } from '../../shared/ui/change-history';
import { AskAssistant } from '../../shared/ui/ask-assistant';
import { PageHeader } from '../../shared/ui/page-header';
import { ConstructionPanel } from './construction-panel';
import { EngineBooksPanel } from './engine-books-panel';
import { PortfoliosPanel } from './portfolios-panel';
import { DowntimePanel } from './downtime-panel';
import { UnprotectedPanel } from './unprotected-panel';

/**
 * Portfolio > Portfolios: every book you hold, its PAPER or LIVE stamp,
 * Rename and New portfolio, the real-money positions with no stop
 * (REQ-EXEC-DOWN-3), the picked one's change history (REQ-UX-AUDIT-1), and
 * the intraday engine books on them (ADV4). It sat under Profile until F3 moved the road to
 * real money into the Portfolio workspace.
 */
@Component({
  selector: 'app-portfolios-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    AskAssistant,
    TranslatePipe,
    PageHeader,
    PortfoliosPanel,
    ConstructionPanel,
    EngineBooksPanel,
    DowntimePanel,
    UnprotectedPanel,
    ChangeHistory,
  ],
  template: `
    <app-page-header
      [title]="'Portfolios' | t"
      [description]="
        'Each portfolio is its own book of cash and holdings. Paper ones trade pretend money.' | t
      "
    >
      @if (ctx.current(); as p) {
        <app-ask-assistant actions kind="portfolio" [itemId]="p.id" [label]="p.name" />
      }
    </app-page-header>
    <app-portfolios-panel (intradayChanged)="engineBooks.load()" />
    <app-downtime-panel />
    <app-unprotected-panel />
    <app-construction-panel />
    <app-engine-books-panel #engineBooks />
    @if (ctx.current(); as p) {
      <app-change-history [portfolioId]="p.id" />
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class PortfoliosPage {
  protected readonly ctx = inject(PortfolioContextService);
}
