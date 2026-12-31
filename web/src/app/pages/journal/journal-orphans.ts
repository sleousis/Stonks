import { ChangeDetectionStrategy, Component, inject, resource } from '@angular/core';

import { JournalService } from '../../api/journal.service';
import type { OrphanedReviewView } from '../../api/models';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { DayPipe } from '../../shared/format.pipes';
import { ErrorState } from '../../shared/ui/states';
import { planLabel } from './journal-format';
import { t } from '../../core/i18n/translate';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { TickerName } from '../../shared/ticker/ticker-name';

/**
 * Reviews whose trade is gone, for example after an import was undone
 * (REQ-BOOKS-JRN-24). They are kept as written, with the ticker and dates
 * of the trade they were about, and never move to another trade. Shown
 * only when there is one.
 */
@Component({
  selector: 'app-journal-orphans',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerName, PrivateTextPipe, TranslatePipe, ErrorState],
  styleUrl: './journal.scss',
  template: `
    @if (orphans.error(); as err) {
      <app-error-state
        [title]="'Could not load the reviews of trades that are gone' | t"
        [error]="err"
        (retry)="orphans.reload()"
      />
    } @else if (orphans.hasValue() && orphans.value().length > 0) {
      <section class="page-section" aria-labelledby="orphans-title">
        <header class="section-head">
          <h2 id="orphans-title">
            {{ 'Reviews of trades that are gone' | t }}
            <span class="count num">{{ orphans.value().length }}</span>
          </h2>
        </header>
        <p class="lead">
          {{
            'The trade these reviews were about is no longer in this portfolio, for example because an import was undone. They are kept here and never move to another trade.'
              | t
          }}
        </p>
        <ul class="legs">
          @for (o of orphans.value(); track o.trade_id) {
            <li class="leg">
              <p class="leg-head">
                <strong class="ticker">{{ o.ticker ?? ('Unknown ticker' | t) }}</strong>
                @if (o.ticker) {
                  <app-ticker-name inline [ticker]="o.ticker" />
                }
                <span class="muted">{{ dates(o) }}</span>
              </p>
              @if (o.review) {
                <p>{{ o.review | privateText }}</p>
              }
              <p class="muted">{{ details(o) }}</p>
            </li>
          }
        </ul>
      </section>
    }
  `,
})
export class JournalOrphans {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly day = new DayPipe();

  protected readonly orphans = resource({
    params: () => ({ portfolio: this.ctx.selectedId() }),
    loader: () => this.journal.orphanedReviews(),
  });

  protected dates(o: OrphanedReviewView): string {
    const entered = this.day.transform(o.entry_at);
    if (!o.exit_at) return t('Entered {day}', { day: entered });
    return t('{from} to {to}', { from: entered, to: this.day.transform(o.exit_at) });
  }

  /** Whether the plan was followed, the playbook, then the tags and mistakes. */
  protected details(o: OrphanedReviewView): string {
    const parts = [planLabel(o.followed_plan), o.playbook_name, ...o.tags, ...o.mistakes];
    return parts.filter((p): p is string => !!p).join(', ');
  }
}
