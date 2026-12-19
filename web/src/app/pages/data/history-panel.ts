import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import type { HistoryCoverage } from '../../api/models';
import { MarketService } from '../../api/market.service';
import { MISSING, formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ErrorState } from '../../shared/ui/states';

/** A first year, or a dash when the lake holds none. */
export function yearCell(year: number | null | undefined): string {
  return year == null ? MISSING : String(year);
}

/** A part of a whole as a percent, or a dash for an empty whole. */
export function shareCell(part: number, whole: number): string {
  return whole ? formatPercent(part / whole, { digits: 0 }) : MISSING;
}

/**
 * How far back the stored history goes per market (REQ-LEAD-HIST-7):
 * prices, delisted names, statements, statements stored live and
 * statements read from the filing itself, counted from the lake. Also the
 * first day with stored analyst estimates (REQ-LEAD-HIST-6), and per year
 * the share of delisted US companies matched to their SEC number and
 * loaded (REQ-LEAD-HIST-11). Hidden until the lake holds prices.
 */
@Component({
  selector: 'app-history-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, ErrorState],
  template: `
    @if (history.error(); as err) {
      <app-error-state
        [title]="'Could not load how far back the data goes' | t"
        [error]="err"
        (retry)="history.reload()"
      />
    } @else if (data(); as h) {
      @if (h.markets?.length) {
        <section class="page-section" aria-labelledby="history-title">
          <header class="section-head">
            <h2 id="history-title">{{ 'How far back the data goes' | t }}</h2>
          </header>
          <div class="section-body">
            <div
              class="scroll"
              tabindex="0"
              role="region"
              [attr.aria-label]="'Stored history per market' | t"
            >
              <table>
                <thead>
                  <tr>
                    <th scope="col">{{ 'Market' | t }}</th>
                    <th scope="col" class="right">{{ 'Names' | t }}</th>
                    <th scope="col" class="right">{{ 'First prices' | t }}</th>
                    <th scope="col" class="right">{{ 'Delisted names' | t }}</th>
                    <th scope="col" class="right">{{ 'First statements' | t }}</th>
                    <th scope="col" class="right">{{ 'First kept at filing' | t }}</th>
                    <th scope="col" class="right">{{ 'First read from a filing' | t }}</th>
                  </tr>
                </thead>
                <tbody>
                  @for (m of h.markets ?? []; track m.market) {
                    <tr>
                      <th scope="row">{{ m.market }}</th>
                      <td class="num right">{{ count(m.names) }}</td>
                      <td class="num right">{{ year(m.first_price_year) }}</td>
                      <td class="num right">{{ count(m.delisted_names) }}</td>
                      <td class="num right">{{ year(m.first_statement_year) }}</td>
                      <td class="num right">{{ year(m.first_live_statement_year) }}</td>
                      <td class="num right">{{ year(m.first_as_filed_year) }}</td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
            <p class="note">
              {{
                'Counted from what is stored here. Statements kept when they were filed, or read from the filing itself, show what was known then. Older ones may hold later corrections.'
                  | t
              }}
            </p>
            @if (h.delisted_us?.length) {
              <h3 class="sub" id="history-delisted-title">
                {{ 'US companies that were delisted, matched to their SEC filings' | t }}
              </h3>
              <div
                class="scroll"
                tabindex="0"
                role="region"
                aria-labelledby="history-delisted-title"
              >
                <table>
                  <thead>
                    <tr>
                      <th scope="col">{{ 'Year delisted' | t }}</th>
                      <th scope="col" class="right">{{ 'Companies' | t }}</th>
                      <th scope="col" class="right">{{ 'Matched' | t }}</th>
                      <th scope="col" class="right">{{ 'Figures loaded' | t }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (d of h.delisted_us ?? []; track d.year) {
                      <tr>
                        <th scope="row" class="num">{{ d.year }}</th>
                        <td class="num right">{{ count(d.delisted) }}</td>
                        <td class="num right">{{ share(d.matched, d.delisted) }}</td>
                        <td class="num right">{{ share(d.loaded, d.delisted) }}</td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
              <p class="note">
                {{
                  'A company that is gone is matched by the SEC number kept with its details, never by its ticker, which a later company may reuse.'
                    | t
                }}
              </p>
            }
            <p class="note">
              @if (h.first_estimate_day; as day) {
                {{ 'Analyst estimates are kept from {day}.' | t: { day: date(day) } }}
              } @else {
                {{ 'No analyst estimates are kept yet.' | t }}
              }
            </p>
          </div>
        </section>
      }
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      max-width: 100%;
      margin-top: 1.5rem;
    }
    .scroll {
      overflow-x: auto;
      max-width: 100%;
    }
    table {
      border-collapse: collapse;
      min-width: 100%;
    }
    th,
    td {
      padding: 0.4rem 0.6rem;
      border-bottom: 1px solid var(--rule);
      text-align: left;
      white-space: nowrap;
    }
    .right {
      text-align: right;
    }
    .sub {
      margin: 1.25rem 0 0.5rem;
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      color: var(--ink-2);
    }
    .note {
      margin: 0.5rem 0 0;
      font-size: var(--text-body);
      max-width: 70ch;
    }
  `,
})
export class HistoryPanel {
  private readonly api = inject(MarketService);
  protected readonly history = resource({ loader: () => this.api.historyCoverage() });
  protected readonly data = computed<HistoryCoverage | null>(() =>
    this.history.hasValue() ? this.history.value() : null,
  );

  protected year(y: number | null | undefined): string {
    return yearCell(y);
  }

  protected count(n: number | null | undefined): string {
    return formatNumber(n ?? 0, { digits: 0 });
  }

  protected share(part: number, whole: number): string {
    return shareCell(part, whole);
  }

  protected date(d: string): string {
    return formatDate(d);
  }
}
