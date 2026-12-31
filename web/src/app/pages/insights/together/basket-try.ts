import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  viewChild,
} from '@angular/core';

import { InsightsService } from '../../../api/insights.service';
import type { BasketLine, BasketView, TogetherRequest } from '../../../api/models';
import { formatDate, formatMoney, formatPercent } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { BusyButton } from '../../../shared/ui/busy-button';
import { HelpTip } from '../../../shared/ui/help-tip';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { AmountLines } from './amount-lines';
import { sameText } from './pair-list';
import { listed } from './risk-ledger';
import { type TypedName, alikeText, betsText, noFigureText } from './together-model';

/** What the page asks for: the portfolio and the days. The basket is added here. */
export type Span = Pick<TogetherRequest, 'period' | 'start' | 'as_of'>;

const NEED_NAME = msg('Add at least one name to try.');
const NEED_AMOUNT = msg('Give an amount above zero for each name.');

interface Change {
  key: string;
  label: string;
  help: string | null;
  before: string;
  after: string;
}

/** The figures of the whole, before and after. */
export function changesOf(b: BasketView, currency: string): Change[] {
  const { before, after } = b;
  if (!after) return [];
  const pct = (v: number | null | undefined) => formatPercent(v, { digits: 1 });
  const largest = (w: typeof before) =>
    w.largest ? `${w.largest} ${pct(w.largest_risk_share)}` : pct(null);
  const money = (v: number) => formatMoney(v, { currency });
  return [
    {
      key: 'bets',
      label: msg('Independent bets'),
      help: 'independent_bets',
      before: betsText(before.independent_bets),
      after: betsText(after.independent_bets),
    },
    {
      key: 'swing',
      label: msg('Swing in a year'),
      help: 'volatility',
      before: pct(before.yearly_swing),
      after: pct(after.yearly_swing),
    },
    {
      key: 'largest',
      label: msg('Carries the most risk'),
      help: null,
      before: largest(before),
      after: largest(after),
    },
    {
      key: 'cash',
      label: msg('Cash'),
      help: null,
      before: money(b.cash_after + b.cost - b.new_money),
      after: money(b.cash_after),
    },
  ];
}

/**
 * Try a basket before buying it (REQ-BOOKS-TOG-9): names and amounts, then
 * the portfolio with and without them over the same days. It only compares.
 * Nothing is ordered, prepared or advised, and a basket with a name nobody
 * can measure gets no "after" at all.
 */
@Component({
  selector: 'app-basket-try',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, AmountLines, HelpTip, ErrorState, LoadingState, TranslatePipe],
  template: `
    <form class="form-grid" (submit)="compare($event)" novalidate>
      <app-amount-lines
        idPrefix="basket"
        [label]="'Names to try' | t"
        [currency]="currency()"
        [names]="names()"
        (namesChange)="names.set($event)"
      />
      @if (problem(); as p) {
        <div class="field">
          <p class="error" role="alert">{{ p }}</p>
        </div>
      }
      <div class="actions">
        <button type="submit" class="btn btn-primary" [appBusy]="data.isLoading()">
          {{ 'Compare' | t }}
        </button>
        <span class="muted note">{{ 'It only compares. Nothing is ordered.' | t }}</span>
      </div>
    </form>

    <div class="result" aria-live="polite">
      @if (data.error(); as err) {
        <app-error-state
          [title]="'Could not compare the basket' | t"
          [error]="err"
          (retry)="data.reload()"
        />
      } @else if (data.isLoading()) {
        <app-loading-state [label]="'Comparing the basket' | t" [rows]="4" />
      } @else if (result(); as r) {
        @if (blind().length) {
          <div class="callout" role="note">
            <p class="callout-title">{{ 'No comparison without its history' | t }}</p>
            @for (b of blind(); track b.ticker) {
              <p>
                <span class="ticker">{{ b.ticker }}</span> {{ b.why }}
              </p>
            }
          </div>
        } @else if (r.after) {
          <table class="table changes">
            <caption class="visually-hidden">
              {{
                'The portfolio before and after the basket' | t
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ 'Figure' | t }}</th>
                <th scope="col" class="end">{{ 'Now' | t }}</th>
                <th scope="col" class="end">{{ 'With the basket' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (c of changes(); track c.key) {
                <tr>
                  <th scope="row">
                    {{ c.label | t }}
                    @if (c.help) {
                      <app-help-tip [term]="c.help" />
                    }
                  </th>
                  <td class="num end">{{ c.before }}</td>
                  <td class="num end after">{{ c.after }}</td>
                </tr>
              }
            </tbody>
          </table>
          <ul class="bought">
            @for (row of bought(); track row.ticker) {
              <li>
                <span class="ticker">{{ row.ticker }}</span>
                <span>{{ row.share }}</span>
                @for (note of row.notes; track note) {
                  <span class="muted">{{ note }}</span>
                }
              </li>
            }
          </ul>
          @if (r.new_money > 0) {
            <p class="hint">
              {{
                'Your cash does not cover it all, so {amount} counts as new money.'
                  | t: { amount: money(r.new_money) }
              }}
            </p>
          }
          <p class="hint">
            {{ days() }}
            {{ 'They say what those days did, not what comes next.' | t }}
          </p>
        }
      }
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-5) var(--column-gap);
      align-items: start;

      @include bp.from-desktop {
        grid-template-columns: 380px minmax(0, 1fr);
      }
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
    .note {
      font-size: var(--text-sm);
    }
    .result {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    .changes {
      width: 100%;
    }
    .changes th[scope='row'] {
      font-weight: var(--weight-regular);
      text-align: left;
    }
    .changes .end {
      text-align: right;
    }
    .after {
      font-weight: var(--weight-semibold);
    }
    /* On a phone the figure takes a line of its own, with now and after under
       it, so a long name or amount never pushes the table past the edge. */
    @include bp.phone {
      .changes tr {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      .changes th:first-child {
        grid-column: 1 / -1;
        border-bottom: 0;
      }
      .changes tbody th[scope='row'] {
        padding-bottom: 0;
      }
      .changes thead th:first-child {
        display: none;
      }
      .changes tbody .end {
        padding-top: var(--space-1);
      }
      .changes .end {
        padding-left: 0;
        text-align: left;
        white-space: normal;
        overflow-wrap: anywhere;
      }
    }
    .bought {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .bought li {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-3);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-md);
    }
    .hint {
      max-width: var(--measure);
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class BasketTry {
  private readonly api = inject(InsightsService);
  /** The picked portfolio (null: your own one) and the days the page shows. */
  readonly portfolio = input<string | null>(null);
  readonly span = input.required<Span>();
  readonly currency = input.required<string>();

  /** Another portfolio starts with an empty basket. */
  protected readonly names = linkedSignal<string | null, TypedName[]>({
    source: this.portfolio,
    computation: () => [],
  });
  private readonly lines = viewChild.required(AmountLines);
  protected readonly problem = signal<string | null>(null);
  private readonly asked = linkedSignal<string | null, BasketLine[] | null>({
    source: this.portfolio,
    computation: () => null,
  });

  protected readonly data = resource({
    params: () => {
      const basket = this.asked();
      return basket ? { portfolio: this.portfolio(), span: this.span(), basket } : undefined;
    },
    loader: ({ params }) =>
      this.api.together({
        source: 'portfolio',
        ...params.span,
        basket: params.basket,
        pairs: false,
      }),
  });

  protected readonly result = computed(() =>
    this.data.hasValue() ? this.data.value().basket : null,
  );
  protected readonly changes = computed(() => {
    const r = this.result();
    return r ? changesOf(r, this.currency()) : [];
  });
  protected readonly blind = computed(() => {
    const names = new Set(this.result()?.unmeasured ?? []);
    return this.data.hasValue()
      ? this.data
          .value()
          .left_out.filter((o) => names.has(o.ticker))
          .map((o) => ({ ticker: o.ticker, why: noFigureText(o) }))
      : [];
  });
  /** The days behind both sides. A young basket name can make them fewer than the page's. */
  protected readonly days = computed(() => {
    const v = this.data.hasValue() ? this.data.value() : null;
    return v?.first_day && v.last_day
      ? t('Both sides use the same days: {n}, from {start} to {end}.', {
          n: v.shared_days,
          start: formatDate(v.first_day),
          end: formatDate(v.last_day),
        })
      : '';
  });
  /** The basket's own names: their part of the money and the risk, and what they repeat. */
  protected readonly bought = computed(() => {
    const pct = (v: number | null | undefined) => formatPercent(v, { digits: 1 });
    return (this.result()?.rows ?? [])
      .filter((r) => r.amount != null)
      .map((r) => ({
        ticker: r.ticker,
        share: t('{money} of the money, {risk} of the risk', {
          money: pct(r.money_after),
          risk: pct(r.risk_after),
        }),
        notes: [
          r.closest
            ? t('Moves most like {ticker} ({alike})', {
                ticker: r.closest,
                alike: alikeText(r.closest_alike),
              })
            : null,
          sameText(r),
          r.in_funds && r.in_funds >= 0.0005
            ? t('{share} of your money is already in it through {funds}', {
                share: pct(r.in_funds),
                funds: listed(r.through ?? []),
              })
            : null,
        ].filter((note) => note !== null),
      }));
  });

  protected money(value: number): string {
    return formatMoney(value, { currency: this.currency() });
  }

  protected async compare(event: Event): Promise<void> {
    event.preventDefault();
    const unknown = await this.lines().problem();
    const names = this.names();
    const basket = names.filter((n): n is Required<TypedName> => !!n.amount);
    const missing = !names.length ? NEED_NAME : basket.length < names.length ? NEED_AMOUNT : null;
    this.problem.set(unknown ?? (missing && t(missing)));
    if (!this.problem()) this.asked.set(basket);
  }
}
