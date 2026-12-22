import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { CoveredCallRowView } from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import {
  formatDate,
  formatMoney,
  formatPrice,
  formatPercent,
  formatQuantity,
} from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

export const DELTAS: readonly number[] = [0.2, 0.3, 0.4];
export const DAYS: readonly number[] = [21, 30, 45];

const REASON: Readonly<Record<string, string>> = {
  no_chain: msg('No stored chain'),
  no_call: msg('No liquid call near these targets'),
};

/** What one holding's row says in its Call column. */
export function callText(row: CoveredCallRowView): string {
  const reason = REASON[row.status];
  if (reason) return t(reason);
  return t('{strike} call, {date}', {
    strike: formatPrice(row.strike ?? null, row.currency),
    date: formatDate(row.expiry ?? null),
  });
}

/**
 * Covered call yield on my holdings (REQ-ADV-OPTVIEW-8): for each stock in
 * your own book with a stored chain, the call nearest the chosen delta and
 * days, its bid as the premium, and that over the price, per trade and
 * per year. Research only, nothing is sold.
 */
@Component({
  selector: 'app-covered-calls-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, EmptyState, ErrorState, LoadingState, NoBook],
  template: `
    <div class="pickers">
      <div class="field">
        <label for="cc-delta">{{ 'Call delta' | t }}</label>
        <select id="cc-delta" class="input" (change)="delta.set(+$any($event.target).value)">
          @for (d of deltas; track d) {
            <option [value]="d" [selected]="d === delta()">{{ d }}</option>
          }
        </select>
      </div>
      <div class="field">
        <label for="cc-days">{{ 'Call expiry in days' | t }}</label>
        <select id="cc-days" class="input" (change)="dte.set(+$any($event.target).value)">
          @for (d of days; track d) {
            <option [value]="d" [selected]="d === dte()">{{ d }}</option>
          }
        </select>
      </div>
    </div>
    @if (book() === 'none') {
      <app-no-book
        [message]="'Covered call yields show here for the stocks your book holds.' | t"
      />
    } @else if (view.error(); as err) {
      <app-error-state
        [title]="'Could not load covered call yields' | t"
        [error]="err"
        (retry)="view.reload()"
      />
    } @else if (!view.hasValue()) {
      <app-loading-state [label]="'Loading covered call yields' | t" [rows]="2" />
    } @else if (view.value().rows.length === 0) {
      <app-empty-state
        compact
        [title]="'No stock holdings' | t"
        [message]="'Covered call yields show here for the stocks your book holds.' | t"
      />
    } @else {
      <div
        class="scroll"
        tabindex="0"
        role="region"
        [attr.aria-label]="'Covered call yields table' | t"
      >
        <table class="cc">
          <thead>
            <tr>
              <th scope="col">{{ 'Holding' | t }}</th>
              <th scope="col" class="num">{{ 'Shares' | t }}</th>
              <th scope="col">{{ 'Call' | t }}</th>
              <th scope="col" class="num">{{ 'Premium' | t }}</th>
              <th scope="col" class="num">{{ 'Yield' | t }}</th>
              <th scope="col" class="num">{{ 'Per year' | t }}</th>
              <th scope="col" class="num">{{ 'Income' | t }}</th>
            </tr>
          </thead>
          <tbody>
            @for (r of view.value().rows; track r.underlying) {
              <tr [attr.data-status]="r.status">
                <th scope="row">{{ r.underlying }}</th>
                <td class="num">{{ number(r.shares) }}</td>
                <td>{{ call(r) }}</td>
                <td class="num">{{ money(r.premium, r.currency) }}</td>
                <td class="num">{{ pct(r.premium_yield) }}</td>
                <td class="num">{{ pct(r.annualized_yield) }}</td>
                <td class="num">
                  {{
                    r.status === 'too_few_shares'
                      ? ('Under 100 shares' | t)
                      : money(r.income, r.currency)
                  }}
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
      <p class="note">
        {{
          'Premium is the call bid per share. Yield is the premium over the price, and per year scales it by the days left. Nothing here sells a call.'
            | t
        }}
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      max-width: 100%;
    }
    .pickers {
      display: flex;
      flex-wrap: wrap;
      gap: 1rem;
      margin-bottom: 0.75rem;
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
    .num {
      text-align: right;
      font-variant-numeric: tabular-nums;
    }
    .note {
      margin: 0.5rem 0 0;
      font-size: var(--text-body);
    }
  `,
})
export class CoveredCallsCard {
  private readonly api = inject(OptionsService);
  private readonly ctx = inject(PortfolioContextService);
  protected readonly book = computed(() => bookState(this.ctx));

  protected readonly deltas = DELTAS;
  protected readonly days = DAYS;
  protected readonly delta = signal(0.3);
  protected readonly dte = signal(30);

  protected readonly view = resource({
    params: () =>
      this.book() === 'ready'
        ? { delta: this.delta(), dte: this.dte(), portfolio: this.ctx.selectedId() }
        : undefined,
    loader: ({ params }) => this.api.coveredCalls(params.delta, params.dte),
  });

  protected call(row: CoveredCallRowView): string {
    return callText(row);
  }

  protected money(v: number | null | undefined, currency: string | null | undefined): string {
    return formatMoney(v ?? null, { currency });
  }

  protected pct(v: number | null | undefined): string {
    return formatPercent(v ?? null);
  }

  protected number(v: number): string {
    return formatQuantity(v);
  }
}
