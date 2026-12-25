import { ChangeDetectionStrategy, Component, inject, input, resource } from '@angular/core';

import { TaxService } from '../../api/tax.service';
import { formatMoney, formatNumber, formatPercent, toneClass } from '../../core/format/format';
import { LeftOutNote, STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { msg, t } from '../../core/i18n/translate';
import { ratesLine } from '../../shared/returns';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * The tax owed so far this year (on a paper portfolio, what it would be):
 * gains realised in the portfolio, short and long term, and the estimated
 * tax at the configured rates, in the base currency. An estimate, not tax
 * advice.
 */
@Component({
  selector: 'app-tax-year-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, ErrorState, LoadingState, LeftOutNote, StaleNote],
  template: `
    <section class="page-section" aria-labelledby="tax-year-title">
      <div class="section-head">
        <h2 id="tax-year-title">
          {{ paper() ? ('Tax if this were real' | t) : ('Tax owed this year' | t) }}
        </h2>
      </div>
      <div class="section-body">
        @if (year.error(); as err) {
          <app-error-state [title]="couldNotEstimate | t" [error]="err" (retry)="year.reload()" />
        } @else if (!year.hasValue()) {
          <app-loading-state [label]="estimating | t" [rows]="2" />
        } @else {
          @let y = year.value();
          <p class="owed">
            <span class="big headline-figure">{{ money(y.estimated_tax, y.base_currency) }}</span>
            <span class="muted">{{
              y.disposals === 1
                ? ('estimated on 1 sale in {year}' | t: { year: y.year })
                : ('estimated on {n} sales in {year}' | t: { n: num(y.disposals), year: y.year })
            }}</span>
          </p>
          <dl class="sums">
            <div>
              <dt>{{ 'Short term gain' | t }}</dt>
              <dd class="num" [class]="tone(y.short_term_gain)">
                {{ money(y.short_term_gain, y.base_currency, true) }}
              </dd>
            </div>
            <div>
              <dt>{{ 'Long term gain' | t }}</dt>
              <dd class="num" [class]="tone(y.long_term_gain)">
                {{ money(y.long_term_gain, y.base_currency, true) }}
              </dd>
            </div>
            <div>
              <dt>{{ 'Tax rates' | t }}</dt>
              <dd>
                {{
                  'Short term {short}, long term {long}'
                    | t: { short: pct(y.rates.short_term), long: pct(y.rates.long_term) }
                }}
              </dd>
            </div>
          </dl>
          @if (y.crypto_rate !== null && y.crypto_rate !== undefined && y.crypto_disposals) {
            <!-- Taxed apart at a flat rate, so never in the figures above (REQ-BOOKS-TAX-18). -->
            <dl class="sums crypto" [attr.aria-label]="'Crypto, taxed apart' | t">
              <div>
                <dt>{{ 'Crypto gain' | t }}</dt>
                <dd class="num" [class]="tone(y.crypto_gain)">
                  {{ money(y.crypto_gain ?? 0, y.base_currency, true) }}
                </dd>
              </div>
              <div>
                <dt>{{ 'Tax on crypto at {rate}' | t: { rate: pct(y.crypto_rate) } }}</dt>
                <dd class="num">{{ money(y.crypto_tax ?? 0, y.base_currency) }}</dd>
              </div>
            </dl>
            <p class="muted">{{ 'Crypto is not part of the figures above.' | t }}</p>
          }
          @if (y.unconverted > 0) {
            <app-left-out-note [text]="leftOut(y.unconverted)" />
          }
          @if ((y.cost_unknown ?? 0) > 0) {
            <app-left-out-note [text]="costUnknown(y.cost_unknown ?? 0)" />
          }
          @if (y.fx_stale_day; as old) {
            <app-stale-note [day]="old" [text]="staleRate | t" />
          }
          @if (rates(y.fx_first_day, y.fx_last_day); as line) {
            <p class="muted">{{ line }}</p>
          }
          <p class="muted">
            {{ 'An estimate at the rates in your settings, not tax advice.' | t }}
          </p>
        }
      </div>
    </section>
  `,
  styles: `
    .owed {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-2);
    }
    .big {
      font-size: var(--text-figure-fluid);
    }
    .owed {
      margin-bottom: var(--space-4);
    }
    .sums {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
      margin: 0 0 var(--space-3);
      border-top: 1px solid var(--rule);
      border-bottom: 1px solid var(--rule);
    }
    .sums > div {
      padding: var(--space-3) var(--space-4) var(--space-3) 0;
    }
    .sums dt {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .sums dd {
      margin: var(--space-1) 0 0;
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    .gain {
      color: var(--up);
    }
    .loss {
      color: var(--down);
    }
  `,
})
export class TaxYearCard {
  protected readonly couldNotEstimate = msg("Could not estimate this year's tax");
  protected readonly estimating = msg("Estimating this year's tax");
  private readonly api = inject(TaxService);

  /** The portfolio shown; a change reloads the estimate. */
  readonly portfolio = input<string | null>(null);
  /** Simulated money: the figure is what the tax would be, not what is owed. */
  readonly paper = input(false);
  /** Grows when a setting or a lot pick was saved: the estimate is read again. */
  readonly version = input(0);

  protected readonly year = resource({
    // Nothing to ask until a portfolio is known: the server has no book to estimate.
    params: () =>
      this.portfolio() ? { portfolio: this.portfolio(), version: this.version() } : undefined,
    loader: () => this.api.year(),
  });

  protected readonly tone = toneClass;
  protected readonly rates = ratesLine;
  protected readonly staleRate = STALE_RATE;
  protected readonly leftOut = (n: number) =>
    n === 1
      ? t('1 sale is left out: no exchange rate converts it.')
      : t('{n} sales are left out: no exchange rate converts them.', { n: formatNumber(n) });
  protected readonly costUnknown = (n: number) =>
    n === 1
      ? t('1 sale is left out: its cost is unknown. Import the trade that bought it.')
      : t('{n} sales are left out: their cost is unknown. Import the trades that bought them.', {
          n: formatNumber(n),
        });
  protected num(v: number): string {
    return formatNumber(v);
  }
  protected pct(v: number): string {
    return formatPercent(v, { digits: 0 });
  }
  protected money(v: number, currency: string, signed = false): string {
    return formatMoney(v, { currency, signed });
  }
}
