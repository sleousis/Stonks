import type { CompanyStatements } from '../../api/generated/types.gen';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

/** The statement lines the server sends as `main`, in words. */
const LINE_WORDS: Record<string, string> = {
  revenue: msg('Revenue'),
  gross_profit: msg('Gross profit'),
  operating_income: msg('Operating income'),
  ebitda: msg('Earnings before interest, tax and depreciation'),
  interest_expense: msg('Interest paid'),
  income_tax_expense: msg('Income tax'),
  net_income: msg('Net income'),
  cash_and_short_term_investments: msg('Cash and short-term investments'),
  current_assets: msg('Current assets'),
  total_assets: msg('Total assets'),
  current_liabilities: msg('Current liabilities'),
  long_term_debt: msg('Long-term debt'),
  total_liabilities: msg('Total liabilities'),
  total_stockholder_equity: msg('Shareholder equity'),
  common_stock_shares_outstanding: msg('Shares outstanding'),
  operating_cash_flow: msg('Cash from operations'),
  capital_expenditures: msg('Capital spending'),
  free_cash_flow: msg('Free cash flow'),
  investing_cash_flow: msg('Cash from investing'),
  financing_cash_flow: msg('Cash from financing'),
  dividends_paid: msg('Dividends paid'),
  sale_purchase_of_stock: msg('Shares issued or bought back'),
};

/** The lines that count shares, not money. */
const SHARE_LINES = new Set(['common_stock_shares_outstanding']);

/** Where a period's figures came from, in words. */
const SOURCE_WORDS = {
  sec: msg('Company filing'),
  vendor: msg('Data provider'),
  both: msg('Filing and provider'),
};

interface StatementColumn {
  end: string;
  filed: string | null;
  source: string;
  /** Named per column only when the periods differ. */
  currency: string | null;
}

export interface StatementTable {
  columns: StatementColumn[];
  rows: { line: string; label: string; cells: string[] }[];
  /** How the amounts read: "Amounts in USD millions." */
  unit: string;
  /** Period ends that fail a check of the statement audit. */
  doubted: string[];
  /** Some figures were stored after their filing day, or have none. */
  late: boolean;
  undated: boolean;
}

/**
 * One statement as a table: a row per line, a column per period, newest
 * first. Money shares one scale, so rows can be compared down the page.
 */
export function statementTable(answer: CompanyStatements): StatementTable {
  const periods = answer.periods ?? [];
  const lines = Object.keys(LINE_WORDS).filter((l) => periods.some((p) => l in p.values));
  const largest = Math.max(
    0,
    ...periods.flatMap((p) =>
      lines.filter((l) => !SHARE_LINES.has(l)).map((l) => Math.abs(p.values[l] ?? 0)),
    ),
  );
  const millions = largest >= 1e7;
  const currencies = new Set(periods.map((p) => p.currency ?? null));
  const shared = currencies.size === 1 ? [...currencies][0] : null;
  const evidence = periods.flatMap((p) => p.sources.map((s) => s.evidence));
  return {
    columns: periods.map((p) => {
      const from = new Set(p.sources.map((s) => s.source));
      return {
        end: p.period_end,
        filed: p.filing_date ?? null,
        source: SOURCE_WORDS[from.size > 1 ? 'both' : from.has('sec') ? 'sec' : 'vendor'],
        currency: currencies.size > 1 ? (p.currency ?? null) : null,
      };
    }),
    rows: lines.map((line) => ({
      line,
      label: LINE_WORDS[line],
      cells: periods.map((p) => cell(p.values[line], SHARE_LINES.has(line), millions)),
    })),
    unit: unitWords(shared, millions),
    doubted: periods.filter((p) => p.failed_checks?.length).map((p) => p.period_end),
    late: evidence.includes('loaded_later'),
    undated: evidence.includes('date_assumed'),
  };
}

/** Amounts in the table's scale, share counts short ("15.1B"). */
function cell(value: number | undefined, shares: boolean, millions: boolean): string {
  if (shares) return formatNumber(value, { compact: true });
  if (value === undefined || !millions) return formatNumber(value, { digits: 0 });
  const scaled = value / 1e6;
  return formatNumber(scaled, { digits: scaled !== 0 && Math.abs(scaled) < 100 ? 1 : 0 });
}

function unitWords(currency: string | null, millions: boolean): string {
  if (currency) {
    return millions
      ? t('Amounts in {currency} millions.', { currency })
      : t('Amounts in {currency}.', { currency });
  }
  return millions ? t('Amounts in millions.') : '';
}
