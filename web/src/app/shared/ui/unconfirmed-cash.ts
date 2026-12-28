import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { UnconfirmedInflow } from '../../api/models';
import { formatDate, formatMoney } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Cash a broker's sync brought in without listing a deposit
 * (REQ-LEAD-CASH-5). It is left out of profit and the returns of those days
 * are not final. Only the broker's own record settles it, so the way on is
 * its statement file, never a form.
 */
@Component({
  selector: 'app-unconfirmed-cash',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (moves().length) {
      <div class="callout" data-tone="warn" role="note">
        <p class="callout-title">{{ 'Cash went up, not confirmed as a deposit' | t }}</p>
        <ul role="list">
          @for (m of newest(); track $index) {
            <li>
              <span class="num">{{ date(m.day) }}</span>
              <span class="num">{{ cash(m.amount) }}</span>
            </li>
          }
        </ul>
        @if (more(); as n) {
          <p>{{ t('And {n} more.', { n }) }}</p>
        }
        <p>
          {{
            'Your broker did not say where it came from. It does not count as profit, and the returns of those days are not final. The next sync or a statement file from your broker settles it.'
              | t
          }}
        </p>
        <a class="text-link touch-link" routerLink="/connections/import">{{
          'Add a statement file' | t
        }}</a>
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .callout {
      margin-top: var(--space-3);
      font-size: var(--text-sm);
    }
    ul {
      display: grid;
      gap: var(--space-1);
      max-width: 22rem;
      margin: var(--space-2) 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-4);
    }
  `,
})
export class UnconfirmedCash {
  readonly moves = input.required<readonly UnconfirmedInflow[]>();
  readonly currency = input<string | null | undefined>(null);

  protected readonly t = t;
  protected readonly newest = computed(() =>
    [...this.moves()].sort((a, b) => b.day.localeCompare(a.day)).slice(0, 3),
  );
  protected readonly more = computed(() => Math.max(0, this.moves().length - 3));
  protected readonly date = (d: string) => formatDate(d);
  protected readonly cash = (v: number) => formatMoney(v, { currency: this.currency() });
}
