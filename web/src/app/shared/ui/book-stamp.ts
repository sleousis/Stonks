import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ModeStamp } from './mode-stamp';
import { isReadOnly } from './portfolio-picker';

/**
 * The shown portfolio's PAPER, BROKER PAPER, LIVE or READ ONLY stamp, for
 * the title of a books page (Journal, Insights, Risk, Cash flows,
 * Behaviour, Tax). It reads the same portfolio the page reads, so the
 * stamp and the numbers never disagree (BOOKS-X-1). Nothing shows until
 * the portfolio list is known (the shell's picker loads it).
 *
 *   <app-page-header title="Journal"><app-book-stamp stamp /></app-page-header>
 */
@Component({
  selector: 'app-book-stamp',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ModeStamp],
  template: `
    @if (portfolio(); as p) {
      <app-mode-stamp
        [live]="p.trading === 'live'"
        [stage]="p.live_stage"
        [readOnly]="readOnly()"
      />
    }
  `,
  styles: `
    :host {
      display: inline-flex;
    }
  `,
})
export class BookStamp {
  private readonly ctx = inject(PortfolioContextService);
  protected readonly portfolio = this.ctx.current;
  protected readonly readOnly = computed(() => {
    const p = this.portfolio();
    return p ? isReadOnly(p) : false;
  });
}
