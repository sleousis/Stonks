import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { BacktestCostsView } from '../../api/models';
import { formatMoney, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { NA } from '../metrics';
import { presetWord } from '../cost-words';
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
    {
      label: msg('Spread and price impact'),
      value: money(c.spread_and_impact),
      help: 'slippage',
      unit: msg('paid through a worse price'),
    },
  ];
}

/**
 * What the trades of a backtest cost: the fee rules by name, then the money
 * and its share of the starting cash.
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
      max-width: 70ch;
      margin: 0 0 var(--space-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
  `,
})
export class BacktestCosts {
  readonly costs = input.required<BacktestCostsView>();
  readonly currency = input<string | null | undefined>(null);

  protected readonly rules = computed(() => costRulesText(this.costs(), this.currency()));
  protected readonly figures = computed(() => costFigures(this.costs(), this.currency()));
}
