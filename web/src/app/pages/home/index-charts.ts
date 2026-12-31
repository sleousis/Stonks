import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { IndexLine } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatNumber, formatPercent, toneClass } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { oldestDay } from '../../core/format/data-day';
import { Sparkline } from '../../shared/chart/sparkline';
import { AsOf, LoadingState } from '../../shared/ui/states';
import { HomeStore } from './home-store';
import { UNREAD } from './markets-view';

interface IndexCell {
  ticker: string;
  name: string;
  change: string;
  tone: 'gain' | 'loss' | '';
  /** The level, or for a fund that stands in, which fund is drawn. */
  level: string;
  standIn: boolean;
  span: string;
  closes: readonly number[];
}

export function indexCell(line: IndexLine): IndexCell {
  return {
    ticker: line.ticker,
    name: line.name,
    change: formatPercent(line.change_pct, { signed: true }),
    tone: toneClass(line.change_pct),
    // A fund's price is not the index's level, so it is never shown as one.
    level: line.stand_in
      ? t('Fund {ticker}', { ticker: line.ticker })
      : formatNumber(line.last, { digits: 2, fixed: true }),
    standIn: line.stand_in,
    span: t('{pct} since {day}', {
      pct: formatPercent(line.span_change_pct, { signed: true, digits: 1 }),
      day: formatDate(line.first_day),
    }),
    closes: line.closes,
  };
}

/**
 * A few index charts (REQ-UX-TODAY-14): the indices of the exchanges you
 * use first, each as its last three months of closes with the last day's
 * change. A fund that stands in for an index is named as one. A chart opens
 * the full one.
 */
@Component({
  selector: 'app-index-charts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, Sparkline, AsOf, LoadingState],
  template: `
    @if (shown && !store.markets.error()) {
      <section class="page-section" aria-labelledby="home-indices">
        <header class="section-head">
          <h2 id="home-indices">{{ 'Indices' | t }}</h2>
        </header>
        @if (!view()) {
          <div class="section-body">
            <app-loading-state [label]="'Loading the index charts' | t" [rows]="3" />
          </div>
        } @else if (unread()) {
          <p class="hint">{{ unreadText | t }}</p>
        } @else if (cells().length === 0) {
          <p class="hint">
            {{
              'No index prices are stored yet. A chart shows once the data holds an index or a fund that follows it, such as SPY.US.'
                | t
            }}
            @if (canLoad()) {
              <a class="text-link" routerLink="/data">{{ 'Open Data' | t }}</a>
            } @else {
              {{ 'Your admin can load them.' | t }}
            }
          </p>
        } @else {
          <ul class="cells" [attr.aria-label]="'Indices' | t">
            @for (c of cells(); track c.ticker) {
              <li>
                <a [routerLink]="['/charts', c.ticker]">
                  <span class="top">
                    <span class="name">{{ c.name }}</span>
                    <span class="change num" [class]="c.tone">{{ c.change }}</span>
                  </span>
                  <app-sparkline class="chart" [values]="c.closes" />
                  <span class="level" [class.num]="!c.standIn" [class.num-text]="c.standIn">{{
                    c.level
                  }}</span>
                  <span class="span num-text">{{ c.span }}</span>
                </a>
              </li>
            }
          </ul>
          <app-as-of class="as-of" [day]="day()" />
        }
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
      container-type: inline-size;
    }
    /* One, two or four beside each other, so four charts never leave one alone. */
    .cells {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      column-gap: var(--space-5);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    @container (min-width: 20rem) {
      .cells {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    @container (min-width: 44rem) {
      .cells {
        grid-template-columns: repeat(4, minmax(0, 1fr));
      }
    }
    li {
      min-width: 0;
      border-bottom: 1px solid var(--rule);
    }
    a:not(.text-link) {
      display: grid;
      gap: 2px;
      padding: var(--space-3) 0;
      color: var(--ink);
      font-size: var(--text-sm);
      text-decoration: none;
    }
    .top {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: 0 var(--space-2);
    }
    .name {
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    a:hover .name,
    a:focus-visible .name {
      text-decoration: underline;
    }
    .chart {
      display: block;
      width: 100%;
      height: 48px;
      margin-block: var(--space-1);
    }
    .level {
      color: var(--ink-2);
    }
    .span {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .as-of,
    .hint {
      padding-top: var(--space-3);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .hint .text-link {
      margin-left: var(--space-1);

      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class IndexCharts {
  protected readonly shown = true;
  protected readonly store = inject(HomeStore);
  private readonly session = inject(SessionService);

  constructor() {
    this.store.need('markets');
  }

  protected readonly view = computed(() =>
    this.store.markets.hasValue() ? this.store.markets.value() : null,
  );
  protected readonly cells = computed(() => (this.view()?.indices ?? []).map(indexCell));
  protected readonly day = computed(() =>
    oldestDay((this.view()?.indices ?? []).map((i) => i.as_of)),
  );
  protected readonly unreadText = UNREAD;
  protected readonly unread = computed(() => !!this.view()?.unread.includes('indices'));
  protected readonly canLoad = computed(() => this.session.can('operations.run'));
}
