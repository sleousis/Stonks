import type { PortfolioRef } from '../../api/portfolios.service';
import { formatDate, formatMoney } from '../../core/format/format';
import type { DetailGroup } from '../../shared/ui/data-table/row-detail';
import type { TableColumn } from '../../shared/ui/data-table/table-types';

/**
 * The portfolios list answers "how is each book doing": the name, its
 * value and day change decide; return, cash, holdings and the strategies
 * it follows support. Money reads in the book's own currency.
 */
export const PORTFOLIO_COLUMNS: TableColumn<PortfolioRef>[] = [
  { key: 'name', label: 'Portfolio', mobile: 'title', priority: 1, hoist: 'never' },
  {
    key: 'value',
    label: 'Value',
    format: 'money',
    currency: (p) => p.base_currency,
    mobile: 'figure',
    priority: 1,
    hoist: 'never',
  },
  {
    key: 'day_change_pct',
    label: 'Day',
    help: 'Day change',
    format: 'signedPercent',
    tone: true,
    mobile: 'figure',
    priority: 1,
    hoist: 'never',
  },
  {
    key: 'total_return',
    label: 'Total return',
    format: 'signedPercent',
    tone: true,
    hoist: 'never',
  },
  { key: 'cash', label: 'Cash', format: 'money', currency: (p) => p.base_currency },
  { key: 'holdings', label: 'Holdings', format: 'integer', measure: true },
  {
    key: 'following',
    label: 'Following',
    help: false,
    format: 'integer',
    value: (p) => p.following?.length ?? 0,
  },
];

/** The strategies a book follows, in words. */
export function followingText(p: PortfolioRef): string {
  const names = p.following ?? [];
  return names.length ? names.join(', ') : 'No strategy yet';
}

/** What a book is: paper or real money, and through what. */
function kindText(p: PortfolioRef): string {
  const money = p.trading === 'live' ? 'Real money' : 'Paper';
  return p.kind === 'broker' ? `${money}, a linked broker account` : `${money}, simulated fills`;
}

/** The row detail: the strategies it follows, then what the book is. */
export function portfolioDetail(p: PortfolioRef): DetailGroup[] {
  return [
    { title: 'Following', items: [{ label: 'Strategies', text: followingText(p), long: true }] },
    {
      title: 'Book',
      items: [
        { label: 'Kind', text: kindText(p) },
        { label: 'Base currency', text: p.base_currency, figure: true },
        {
          label: 'Starting cash',
          text:
            p.initial_cash == null
              ? 'The usual starting amount'
              : formatMoney(p.initial_cash, { currency: p.base_currency }),
          figure: p.initial_cash != null,
        },
        { label: 'Opened', text: formatDate(p.created_at), figure: true },
      ],
    },
  ];
}
