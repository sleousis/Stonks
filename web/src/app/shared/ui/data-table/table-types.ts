import type { PillTone } from '../status-pill';

/**
 * How a cell's value reads. Every format goes through `formatCell`
 * (cell-format.ts), so a figure looks the same in every table.
 */
export type CellFormat =
  | 'text'
  | 'number'
  | 'integer'
  | 'money'
  | 'signedMoney'
  /** A price per share or coin: small ones keep their figures. */
  | 'price'
  /** Shares, coins or contracts, as the order was sized. */
  | 'quantity'
  | 'percent'
  | 'signedPercent'
  | 'ratio'
  | 'score'
  | 'date'
  | 'datetime'
  | 'time'
  | 'ago'
  | 'duration'
  | 'onOff'
  | 'yesNo'
  | 'tags'
  | 'ticker'
  | 'status'
  | 'side'
  | 'mode';

export type CellValue = string | number | boolean | null | undefined;

interface ColumnBase<T> {
  /** Unique id; also the row property read when `value` is omitted. */
  key: string;
  label: string;
  /** Second header line in muted text: a unit or what a score means ("Sharpe", "US$"). */
  sub?: string;
  /** Accessor used for display and sorting. */
  value?: (row: T) => CellValue;
  /**
   * Text for the cell when the formats do not fit (a unit per column, say).
   * Sorting still uses `value`. Empty values show a dash without calling it.
   */
  display?: (row: T) => string;
  /**
   * A short reason word for an empty cell when the cause is known ("Not
   * recorded", "No price yet"), so a dash never reads as zero or broken.
   */
  missing?: string | ((row: T) => string | null);
  /** Defaults to `end` for numeric formats. */
  align?: 'start' | 'end';
  /**
   * The column holds a ticker: the cell is set in Martian Mono (`.ticker`).
   * Defaults to true for the `ticker` key and the `ticker` format. A cell
   * template marks its own ticker element with `class="ticker"` instead.
   */
  ticker?: boolean;
  /** Defaults to true. */
  sortable?: boolean;
  /** Colour numbers by sign (gain/loss). Money and percents then always show their sign. */
  tone?: boolean;
  /**
   * Phone list layout: `title` is the item's name (the key column, a ticker
   * or a strategy), `figure` sits on the right of the name at 15px (a second
   * figure column goes muted under it), `inline` goes under the name
   * without a label, `hide` drops the column on phones, and the default
   * shows a label over its value, two to a line (four at most; the rest go
   * into the row detail). On tablets, `show` keeps a priority 2 column in
   * the table.
   */
  mobile?: 'title' | 'figure' | 'inline' | 'show' | 'hide';
  /**
   * Text that can run to two lines (a name, a short reason): the cell wraps
   * at about 40 characters. Longer text belongs in the row detail
   * (`priority: 3`).
   */
  wrap?: boolean;
  /**
   * Glossary key for the header's help tip. Defaults to the label, so metric
   * columns ("Sharpe", "Drawdown") get one automatically; `false` hides it.
   */
  help?: string | false;
  /** Decimal places for number, percent and money; default: one precision per column. */
  digits?: number;
  /**
   * 1 decides (always shown), 2 supports (hidden on tablets when the row
   * has a detail, unless `mobile: 'show'`), 3 detail (only in the row
   * detail). Default 2; the first column and the phone title are 1.
   */
  priority?: 1 | 2 | 3;
  /** Group heading in the row detail ("Order", "Costs", "Audit"). Default "More". */
  group?: string;
  /**
   * `auto` (default): when every row holds the same value (3 rows or more),
   * the column leaves the table and shows once in "Same for every row".
   * `never` for the title and any column whose sameness is news.
   */
  hoist?: 'auto' | 'never';
  /**
   * A column with no value in any row leaves the table. A row that says why
   * it has none ("Day 12 of at least 63") keeps it: return true for it.
   */
  keepEmpty?: (row: T) => boolean;
  /** A count or measure that takes part in the all-zero check (`zeroNote`). */
  measure?: boolean;
  /** Offer the column's values as filter pills (a closed set: status, kind, side). */
  facet?: boolean;
  /** Searched by the text filter. Default: text, ticker and tags columns. */
  searchable?: boolean;
  /** Status format: the vocabulary word and pill tone for the raw value. */
  status?: (row: T) => { word: string; tone?: PillTone; status?: string } | null;
  /** Tags format: the tag words; default splits the value on commas and humanizes. */
  tags?: (row: T) => readonly string[];
  /** Duration format: milliseconds (start and end turned into ms by the page). */
  duration?: (row: T) => number | null | undefined;
  /** Mode format: true for a live book. */
  live?: (row: T) => boolean;
}

type MoneyFormat = 'money' | 'signedMoney' | 'price';
type RowCurrency<T> = (row: T) => string | null | undefined;

/**
 * One column. A money column names the currency of each row (ISO 4217), so a
 * table cannot show an amount without one (REQ-UX-MONEY-10). Null means the
 * currency is unknown, and the amount then has no symbol.
 */
export type TableColumn<T> = ColumnBase<T> &
  (
    | { format: MoneyFormat; currency: RowCurrency<T> }
    | { format?: Exclude<CellFormat, MoneyFormat>; currency?: RowCurrency<T> }
  );

export interface SortState {
  key: string;
  dir: 'asc' | 'desc';
}

export interface PageRequest {
  offset: number;
  limit: number;
}

/** Server mode: the filter the page should apply when it refetches. */
export interface FilterState {
  query: string;
  facets: Readonly<Record<string, string>>;
}

/** What an empty table says: what would fill it, why it is empty, one action. */
export interface TableEmpty {
  title: string;
  message?: string | null;
  /** A button label; the table emits `emptyAction` when pressed. */
  action?: string;
  /** A router link instead of a button. */
  link?: string;
}
