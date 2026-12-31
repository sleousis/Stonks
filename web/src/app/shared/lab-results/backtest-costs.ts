import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { BacktestCostsView, MarketTaxGapView } from '../../api/models';
import { formatDate, formatMoney, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { NA } from '../metrics';
import { presetWord, taxWord } from '../cost-words';
import { type Figure, FigureGrid } from './result-figures';

/**
 * Which fee rules priced the trades of a backtest. The broker schedule is
 * named only when the server says it priced a trade, so a preset that did not
 * apply never looks as if it did.
 */
export function costRulesText(c: BacktestCostsView, currency: string | null | undefined): string {
  const names = c.schedules ?? [];
  const schedules = names.map(presetWord).join(', ');
  const out: string[] = [];
  if (c.preset === 'zero') {
    out.push(t('This test ran without trading costs, so it looks better than it would be.'));
  } else if (schedules) {
    out.push(
      c.source === 'configured'
        ? t('Charged with the default costs, which use {schedules}.', { schedules })
        : t('Charged with {schedules}.', { schedules }),
    );
    // The IBKR schedules hold its prices for US shares.
    if (names.some(isIbkr) && currency && currency !== 'USD')
      out.push(t('These are the prices for US shares. Other markets cost something else.'));
  } else if (c.preset && isIbkr(c.preset)) {
    out.push(
      t('{schedule} cover shares only, so these trades paid the typical costs.', {
        schedule: presetWord(c.preset),
      }),
    );
  } else {
    out.push(sourceText(c));
  }
  return out.join(' ');
}

function isIbkr(name: string): boolean {
  return name.startsWith('ibkr_');
}

function sourceText(c: BacktestCostsView): string {
  switch (c.source) {
    case 'configured':
      return t('Charged with the default costs your admin set up.');
    case 'flat':
      return t('Charged with your flat slippage and fee.');
    case 'custom':
      return t('Charged with the costs sent with the test.');
    default:
      return c.preset === 'realistic'
        ? t('Charged with the typical costs.')
        : t('Charged with {schedules}.', { schedules: presetWord(c.preset ?? '') });
  }
}

/** The money the trades cost, and what it was made of. */
export function costFigures(c: BacktestCostsView, currency: string | null | undefined): Figure[] {
  const money = (v: number | null) => (v === null ? NA : formatMoney(v, { currency }));
  return [
    {
      label: msg('Total cost'),
      value: money(c.total),
      unit:
        c.share_of_start === null
          ? undefined
          : t('{share} of the starting cash', { share: formatPercent(c.share_of_start) }),
    },
    { label: msg('Fees'), value: money(c.fees), unit: msg('commissions and other charges') },
    ...(c.taxes?.length
      ? [
          {
            label: msg('Market taxes'),
            value: money(c.taxes.reduce((sum, tax) => sum + (tax.amount ?? 0), 0)),
            unit: msg('charged by the country of the company'),
          },
        ]
      : []),
    {
      label: msg('Spread and price impact'),
      value: money(c.spread_and_impact),
      help: 'slippage',
      unit: msg('paid through a worse price'),
    },
    ...(c.conversion
      ? [
          {
            label: msg('Currency conversion'),
            value: money(c.conversion),
            unit: msg('to trade shares in another currency'),
          },
        ]
      : []),
  ];
}

/** Tickers named in a note before "and N more". */
const NAMED = 5;

const GAPS: Record<MarketTaxGapView['reason'], string> = {
  company_unknown: msg(
    'The data does not say where the company is based, so no market tax was charged: {names}.',
  ),
  size_unknown: msg(
    'Shares of small companies are not taxed. The size of these is not known, so the tax was charged: {names}.',
  ),
  kind_unknown: msg(
    'The data does not say if this is a share or a fund, so it was taxed as a share: {names}.',
  ),
};

/** One sentence per thing the data lacked to tax a trade for certain. */
export function taxNotes(c: BacktestCostsView): string[] {
  return (Object.keys(GAPS) as MarketTaxGapView['reason'][]).flatMap((reason) => {
    const tickers = (c.tax_gaps ?? []).filter((g) => g.reason === reason).map((g) => g.ticker);
    if (!tickers.length) return [];
    const shown = tickers.slice(0, NAMED).join(', ');
    const n = tickers.length - NAMED;
    const names = n > 0 ? t('{names} and {n} more', { names: shown, n }) : shown;
    return [t(GAPS[reason], { names })];
  });
}

/**
 * What the trades of a backtest cost: the fee rules by name, then the money
 * and its share of the starting cash. Each market tax is named with the
 * official page its rate comes from (REQ-LAB-DATA-22).
 *
 *   <app-backtest-costs [costs]="r.costs" [currency]="r.currency" />
 */
@Component({
  selector: 'app-backtest-costs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FigureGrid, TranslatePipe],
  template: `
    <h3>{{ 'Trading costs' | t }}</h3>
    <p class="muted">{{ rules() }}</p>
    <app-figure-grid [label]="'Trading costs' | t" [figures]="figures()" />
    @if (taxes().length) {
      <ul [attr.aria-label]="'Market taxes' | t">
        @for (tax of taxes(); track tax.name) {
          <li>
            <span>{{ tax.word }}</span>
            <span class="num">{{ tax.amount }}</span>
            @for (rate of tax.rates; track rate.text) {
              <a [href]="rate.source" target="_blank" rel="noopener noreferrer"
                >{{ rate.text
                }}<span class="visually-hidden"> {{ '(opens in a new tab)' | t }}</span></a
              >
            }
          </li>
        }
      </ul>
    }
    @for (note of notes(); track note) {
      <p class="muted after">{{ note }}</p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    h3 {
      margin-bottom: var(--space-2);
      font-size: var(--text-md);
    }
    p {
      max-width: var(--measure);
      margin: 0 0 var(--space-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    p.after {
      margin: var(--space-2) 0 0;
    }
    ul {
      display: grid;
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
      font-size: var(--text-sm);
    }
    li {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      column-gap: var(--space-3);
    }
    li a {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
    }
  `,
})
export class BacktestCosts {
  readonly costs = input.required<BacktestCostsView>();
  readonly currency = input<string | null | undefined>(null);

  protected readonly rules = computed(() => costRulesText(this.costs(), this.currency()));
  protected readonly taxes = computed(() =>
    (this.costs().taxes ?? []).map((tax) => ({
      name: tax.name,
      word: taxWord(tax.name, tax.label),
      amount: tax.amount === null ? NA : formatMoney(tax.amount, { currency: this.currency() }),
      rates: tax.rates.map((r) => ({
        source: r.source,
        text: t('{rate} since {day}, official page', {
          rate: formatPercent(r.bps / 10_000),
          day: formatDate(r.since),
        }),
      })),
    })),
  );
  protected readonly notes = computed(() => taxNotes(this.costs()));
  protected readonly figures = computed(() => costFigures(this.costs(), this.currency()));
}
