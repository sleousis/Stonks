import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { JournalService } from '../../api/journal.service';
import type { MistakeFlagView } from '../../api/models';
import { formatMoney } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ErrorState } from '../../shared/ui/states';

/**
 * The mistakes you tagged that cost money in 3 or more trades of the last 30
 * days (REQ-BOOKS-JRN-20). It says what happened, never what to trade, and
 * shows nothing when there is nothing to say.
 */
@Component({
  selector: 'app-journal-mistakes',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, ErrorState],
  template: `
    @if (flags.error(); as err) {
      <app-error-state
        [title]="'Could not check your tagged mistakes' | t"
        [error]="err"
        (retry)="flags.reload()"
      />
    } @else if (lines().length) {
      <section class="callout" data-tone="warn" aria-labelledby="mistakes-title">
        <h2 id="mistakes-title" class="callout-title">
          {{ 'Mistakes that cost money in the last 30 days' | t }}
        </h2>
        <ul>
          @for (line of lines(); track line) {
            <li>{{ line }}</li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    .callout {
      margin-bottom: var(--space-4);
    }
    h2 {
      margin: 0;
      font-size: inherit;
    }
    ul {
      margin: var(--space-1) 0 0;
      padding-left: var(--space-4);
    }
    li {
      overflow-wrap: anywhere;
    }
  `,
})
export class JournalMistakes {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly flags = resource({
    params: () => ({ portfolio: this.ctx.selectedId() }),
    loader: () => this.journal.costlyMistakes(),
  });
  protected readonly lines = computed(() => {
    if (!this.flags.hasValue()) return [];
    const { flags, base_currency } = this.flags.value();
    return flags.map((f) => mistakeLine(f, base_currency));
  });
}

/** "late exit" was on 3 losing trades, which lost $120.00 together. */
export function mistakeLine(f: MistakeFlagView, currency: string): string {
  const values = { mistake: f.mistake, amount: formatMoney(Math.abs(f.lost), { currency }) };
  return f.losing_trades === 1
    ? t('"{mistake}" was on 1 losing trade, which lost {amount}.', values)
    : t('"{mistake}" was on {n} losing trades, which lost {amount} together.', {
        ...values,
        n: f.losing_trades,
      });
}
