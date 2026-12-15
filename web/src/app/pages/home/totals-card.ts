import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { PortfolioService } from '../../api/portfolio.service';
import { formatDate, formatMoney, formatNumber } from '../../core/format/format';
import { STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { StatTile } from '../../shared/ui/stat-tile';
import { ErrorState } from '../../shared/ui/states';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Admins: totals across every trader, under their own portfolio on Today.
 * Never anyone's holdings. Too few traders with real money to sum without
 * showing someone's: nothing at all here, not an empty panel (M3). Insights
 * says once why the totals are held back.
 */
@Component({
  selector: 'app-totals-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, StatTile, ErrorState, StaleNote],
  template: `
    @if (suppressed()) {
      <!-- Held back: Today stays quiet, Insights explains. -->
    } @else if (totals.error(); as err) {
      <section class="panel" aria-labelledby="home-totals">
        <div class="panel-head">
          <h2 id="home-totals">{{ 'All traders' | t }}</h2>
        </div>
        <app-error-state
          [title]="'Could not load totals' | t"
          [error]="err"
          (retry)="totals.reload()"
        />
      </section>
    } @else if (totals.hasValue()) {
      <section class="panel" aria-labelledby="home-totals">
        <div class="panel-head">
          <h2 id="home-totals">{{ 'All traders' | t }}</h2>
        </div>
        <div class="stat-strip tiles">
          <app-stat-tile
            bare
            label="Real money"
            [value]="liveValue()"
            [detail]="liveDetail()"
            [help]="false"
          />
          <app-stat-tile
            bare
            label="Paper"
            [value]="paperValue()"
            [detail]="paperDetail()"
            [help]="false"
          />
          <app-stat-tile bare label="Portfolios" [value]="portfolios()" [help]="false" />
          <app-stat-tile bare label="Traders" [value]="owners()" [help]="false" />
        </div>
        <div class="panel-body">
          <p class="hint">
            {{
              "Sums only, each book converted to {currency}. Paper and real money are never added together. Admins never see anyone's holdings."
                | t: { currency: currency() }
            }}
          </p>
          @if (fxDate(); as d) {
            <p class="hint">
              {{ 'Converted at the exchange rates known on {date}.' | t: { date: d } }}
            </p>
          }
          @if (totals.value().fx_stale_day; as old) {
            <app-stale-note [day]="old" [text]="staleRate | t" />
          }
          @if (missing(); as m) {
            <p class="hint">
              {{ 'Left out until an exchange rate is loaded: {list}.' | t: { list: m } }}
            </p>
          }
        </div>
      </section>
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
    /* Sums in one divided strip: the page's one headline figure stays in My portfolio. */
    .tiles {
      grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
      border-bottom: 1px solid var(--rule);
    }
    .hint {
      font-size: var(--text-xs);
      color: var(--muted);
    }
  `,
})
export class TotalsCard {
  private readonly api = inject(PortfolioService);
  protected readonly staleRate = STALE_RATE;
  protected readonly totals = resource({ loader: () => this.api.totals() });
  /** Too few live owners to sum without showing someone's money: the API sends zeros. */
  protected readonly suppressed = computed(
    () => this.totals.hasValue() && this.totals.value().suppressed === true,
  );

  protected readonly currency = computed(() =>
    this.totals.hasValue() ? (this.totals.value().currency ?? 'EUR') : 'EUR',
  );
  private group(kind: 'paper' | 'live') {
    return this.totals.hasValue() ? this.totals.value()[kind] : undefined;
  }
  private counted(kind: 'paper' | 'live'): string {
    const n = this.group(kind)?.portfolios ?? 0;
    return n === 1 ? t('1 portfolio') : t('{n} portfolios', { n: formatNumber(n) });
  }
  protected readonly liveValue = computed(() =>
    formatMoney(this.group('live')?.total_value ?? 0, { currency: this.currency() }),
  );
  protected readonly paperValue = computed(() =>
    formatMoney(this.group('paper')?.total_value ?? 0, { currency: this.currency() }),
  );
  protected readonly liveDetail = computed(() => this.counted('live'));
  protected readonly paperDetail = computed(() => this.counted('paper'));
  protected readonly missing = computed(() =>
    this.totals.hasValue() ? (this.totals.value().fx_missing ?? []).join(', ') : '',
  );
  /** REQ-PORT-PNL-18: the day of the rates every sum was converted at. */
  protected readonly fxDate = computed(() => {
    const day = this.totals.hasValue() ? this.totals.value().fx_date : null;
    return day ? formatDate(day) : '';
  });
  protected readonly portfolios = computed(() =>
    this.totals.hasValue() ? formatNumber(this.totals.value().portfolios) : '',
  );
  protected readonly owners = computed(() =>
    this.totals.hasValue() ? formatNumber(this.totals.value().owners) : '',
  );
}
