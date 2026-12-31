import type { PortfolioRef } from '../../api/portfolios.service';
import { formatDate, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { DetailGroup } from '../../shared/ui/data-table/row-detail';
import type { TableColumn } from '../../shared/ui/data-table/table-types';

/**
 * The portfolios list answers "how is each book doing": the name, its
 * value and day change decide; return, cash, holdings and the strategies
 * it follows support. Money reads in the book's own currency.
 */
export const PORTFOLIO_COLUMNS: TableColumn<PortfolioRef>[] = [
  { key: 'name', label: msg('Portfolio'), mobile: 'title', priority: 1, hoist: 'never' },
  {
    key: 'value',
    label: msg('Value'),
    format: 'money',
    currency: (p) => p.base_currency,
    mobile: 'figure',
    priority: 1,
    hoist: 'never',
  },
  {
    key: 'day_change_pct',
    label: msg('Day'),
    help: 'Day change',
    format: 'signedPercent',
    tone: true,
    mobile: 'figure',
    priority: 1,
    hoist: 'never',
  },
  {
    key: 'total_return',
    label: msg('Total return'),
    sub: 'TWR',
    format: 'signedPercent',
    tone: true,
    hoist: 'never',
  },
  // The method and the days behind the total return (REQ-BOOKS-PNL-10).
  {
    key: 'total_return_label',
    label: msg('Return covers'),
    value: (p) =>
      p.total_return_label && p.total_return_not_final
        ? t('{covers}, not final', { covers: p.total_return_label })
        : p.total_return_label,
    priority: 3,
    group: msg('Returns'),
    hoist: 'never',
    help: false,
  },
  { key: 'cash', label: msg('Cash'), format: 'money', currency: (p) => p.base_currency },
  { key: 'holdings', label: msg('Holdings'), format: 'integer', measure: true },
  {
    key: 'following',
    label: msg('Following'),
    help: false,
    format: 'integer',
    value: (p) => p.following?.length ?? 0,
  },
];

/** The strategies a book follows, in words. */
export function followingText(p: PortfolioRef): string {
  const names = p.following ?? [];
  return names.length ? names.join(', ') : t('No strategy yet');
}

/** What a book is: paper or real money, and through what. */
function kindText(p: PortfolioRef): string {
  const live = p.trading === 'live';
  if (p.kind === 'broker') {
    return live ? t('Real money, a linked broker account') : t('Paper, a linked broker account');
  }
  return live ? t('Real money, simulated fills') : t('Paper, simulated fills');
}

/** The row detail: the strategies it follows, then what the book is. */
export function portfolioDetail(p: PortfolioRef): DetailGroup[] {
  return [
    {
      title: t('Following'),
      items: [{ label: t('Strategies'), text: followingText(p), long: true }],
    },
    {
      title: t('Book'),
      items: [
        { label: t('Kind'), text: kindText(p) },
        { label: t('Base currency'), text: p.base_currency, figure: true },
        {
          label: t('Starting cash'),
          text:
            p.initial_cash == null
              ? t('The usual starting amount')
              : formatMoney(p.initial_cash, { currency: p.base_currency }),
          figure: p.initial_cash != null,
        },
        { label: t('Opened'), text: formatDate(p.created_at), figure: true },
      ],
    },
  ];
}
