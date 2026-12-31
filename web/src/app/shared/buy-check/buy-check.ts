import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { BuyableService } from '../../api/buyable.service';
import type { BuyableView } from '../../api/models';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * May you buy it with real money? (REQ-LEAD-COST-5). The one answer shown
 * wherever a person picks an instrument or a strategy: up to five names,
 * each with its reason. On paper it only informs. `real` says the money is
 * real, so what you may not buy is refused there.
 *
 *   <app-buy-check [strategyId]="id()" [portfolioId]="portfolio()" />
 *   <app-buy-check [answer]="preview.buyable" [real]="true" />
 *
 * Quiet until there is an answer: a check that fails to load says nothing,
 * since the rules run again on the order itself.
 */
@Component({
  selector: 'app-buy-check',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (shown(); as v) {
      @if (!v.checked) {
        <p class="quiet">
          {{ 'Stonks cannot say yet what you may buy with real money.' | t }}
          <a
            class="text-link"
            routerLink="/going-live"
            fragment="account-profile"
            [queryParams]="portfolioId() ? { portfolio: portfolioId() } : {}"
            >{{ 'Say where your account is' | t }}</a
          >
        </p>
      } @else if (v.buyable) {
        <p class="quiet">{{ 'You may buy all of it with real money.' | t }}</p>
      } @else {
        <div class="callout" data-tone="warn" role="note">
          <p class="callout-title">{{ title(v) }}</p>
          <ul>
            @for (n of v.names; track n.ticker) {
              <li>
                <span class="ticker">{{ n.ticker }}</span> {{ n.reason }}
              </li>
            }
          </ul>
          @if (more(v); as m) {
            <p>{{ m }}</p>
          }
          <p>
            {{
              real()
                ? ('Pick something else. A plan with real money takes only what you may buy.' | t)
                : ('You can still try it on paper.' | t)
            }}
          </p>
        </div>
      }
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host:empty {
      display: none;
    }
    .quiet {
      margin: 0;
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    ul {
      display: grid;
      gap: var(--space-1);
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
    }
    li {
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .callout p {
      margin-bottom: 0;
      font-size: var(--text-sm);
    }
  `,
})
export class BuyCheck {
  private readonly api = inject(BuyableService);

  /** The tickers a person picked. */
  readonly tickers = input<readonly string[]>([]);
  /** Or a strategy: everything it can choose is checked. */
  readonly strategyId = input<string | null>(null);
  readonly portfolioId = input<string | null>(null);
  /** An answer the page already has (a plan's preview); nothing is asked then. */
  readonly answer = input<BuyableView | null | undefined>(undefined);
  /** The money is real: what you may not buy is refused, not only named. */
  readonly real = input(false);

  private readonly asked = resource({
    params: () => {
      if (this.answer() !== undefined) return undefined;
      const strategyId = this.strategyId();
      const tickers = this.tickers();
      if (!strategyId && !tickers.length) return undefined;
      return { strategyId: strategyId ?? undefined, tickers, portfolioId: this.portfolioId() };
    },
    loader: ({ params }) => this.api.check(params),
  });

  protected readonly shown = computed<BuyableView | null>(
    () => this.answer() ?? (this.asked.hasValue() ? this.asked.value() : null),
  );

  protected title(v: BuyableView): string {
    const n = v.blocked ?? v.names?.length ?? 0;
    return n === 1
      ? t('You may not buy this one with real money')
      : t('You may not buy {n} of these with real money', { n });
  }

  /** "And 3 more." past the five names shown. */
  protected more(v: BuyableView): string | null {
    const rest = (v.blocked ?? 0) - (v.names?.length ?? 0);
    return rest > 0 ? t('And {n} more.', { n: rest }) : null;
  }
}
