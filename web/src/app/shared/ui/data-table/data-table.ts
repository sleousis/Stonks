// The one table of the console. API in short (see table-types.ts for every
// column field and docs in pattern order):
//
//   <app-data-table caption="Data updates" [rows]="runs" [columns]="cols"
//     [rowKey]="byId" [loading]="res.isLoading()" [error]="res.error()"
//     (retry)="res.reload()" [empty]="{ title: 'No data updates yet', message: '...' }"
//     zeroNote="Nothing has run yet: ..." density="compact" phone="cards"
//     storageKey="data-updates" [pinned]="bestId">
//     <ng-template appCell="status" [appCellOf]="runs" let-row>...</ng-template>
//     <ng-template appRowDetail [appRowDetailOf]="runs" let-row>...</ng-template>
//   </app-data-table>
//
// - Columns: `priority` 1 decides, 2 supports, 3 only in the row detail
//   (grouped by `group`). `format` runs through formatCell (cell-format.ts):
//   one precision per column, a shared currency once in the header.
// - Same for every row: with 3 rows or more, a column with one value in
//   every row shows once above the table (`hoist: 'never'` opts out); an
//   empty column is dropped. Client mode only.
// - States: `loading` (skeleton), `busy` (dimmed rows), `error` plus
//   `(retry)`, `empty` (title, reason, action), filtered empty, `zeroNote`
//   (every `measure` column zero: they hide, the note says why).
// - Sort and filter: every value column sorts in client mode; server mode
//   sorts only with `serverSort` (emits `sortChange`). The filter bar shows
//   over 20 rows or with a `facet` column; server mode emits `filterChange`.
// - Tickers: a `ticker` column shows the instrument's name under the code
//   (unless the table has a `name` column) and a Watch button (`watch`).
// - Address: `urlKey="orders"` keeps sort, page, search and filters in it.
// - Phones: cards (title, one figure, one meta line, 4 labelled fields, a
//   Details button) or `phone="scroll"` for a dense figure grid.

import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  Directive,
  ElementRef,
  TemplateRef,
  computed,
  contentChild,
  contentChildren,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { jsonCodec, readStored, writeStored } from '../../../core/storage/stored';
import { HelpTip } from '../help-tip';
import { ModeStamp } from '../mode-stamp';
import { SideTag } from '../side-tag';
import { EmptyState, ErrorState } from '../states';
import { StatusPill } from '../status-pill';
import { TICKER_HELP } from '../../ticker/instrument-names.service';
import { TickerName } from '../../ticker/ticker-name';
import { WatchButton } from '../../ticker/watch-button';
import { ValueText } from '../value-text';
import {
  type CellText,
  columnDigitsFor,
  currencyLabel,
  formatCell,
  headerCurrency,
  isFigureFormat,
  isMissing,
  isTextFigureFormat,
  isWordText,
  isNumericFormat,
  rawValue,
} from './cell-format';
import { RowDetail } from './row-detail';
import { NO_ADDRESS, type TableAddress, tableAddress } from './table-address';
import { type FacetGroup, TableToolbar } from './table-toolbar';
import {
  HOIST_MIN_ROWS,
  allZero,
  constantColumns,
  facetCounts,
  filterRows,
  priorityFor,
} from './table-shape';
import type {
  CellValue,
  FilterState,
  PageRequest,
  SortState,
  TableColumn,
  TableEmpty,
} from './table-types';

export type {
  CellFormat,
  CellValue,
  FilterState,
  PageRequest,
  SortState,
  TableColumn,
  TableEmpty,
} from './table-types';
export { RowDetail } from './row-detail';

export interface TableCellContext<T> {
  $implicit: T;
}

/**
 * Custom cell template for a column key; the row is the implicit context.
 * Pass the same rows to `appCellOf` so `row` is typed in the template.
 *
 *   <ng-template appCell="status" [appCellOf]="strategies" let-row>
 *     <app-status-pill [status]="row.status" />
 *   </ng-template>
 */
@Directive({ selector: 'ng-template[appCell]' })
export class TableCell<T = unknown> {
  readonly column = input.required<string>({ alias: 'appCell' });
  /** Only used for template type-checking of `let-row`. */
  readonly appCellOf = input<readonly T[]>([]);
  readonly template = inject<TemplateRef<TableCellContext<unknown>>>(TemplateRef);

  static ngTemplateContextGuard<T>(
    // eslint-disable-next-line @typescript-eslint/no-unused-vars -- type guard signature
    _dir: TableCell<T>,
    // eslint-disable-next-line @typescript-eslint/no-unused-vars -- type guard signature
    ctx: unknown,
  ): ctx is TableCellContext<T> {
    return true;
  }
}

/** A table column with where it shows. */
interface PlacedColumn<T> {
  col: TableColumn<T>;
  priority: 1 | 2 | 3;
  /** Hidden on tablets (it is in the row detail there). */
  tabletHide: boolean;
  /** A labelled field past the fourth on a phone card: in the detail there. */
  cardExtra: boolean;
}

interface DetailEntry<T> {
  col: TableColumn<T>;
  long: boolean;
  /** Only shown at this size; the column is in the table otherwise. */
  only: 'tablet' | 'phone' | null;
}

interface DetailGroupOf<T> {
  title: string;
  entries: DetailEntry<T>[];
}

interface Stored {
  sort?: SortState | null;
  facets?: Record<string, string>;
}

const CARD_FIELDS = 4;
const FILTER_ROWS = 20;
const TIME_FORMATS = new Set(['date', 'datetime', 'time', 'ago']);
let nextId = 0;

const STORED = jsonCodec<Stored>((v) => (v && typeof v === 'object' ? (v as Stored) : undefined));

function readTableState(key: string | null): Stored {
  return key ? readStored(`stonks.table.${key}`, STORED, {}) : {};
}

/**
 * Sortable, paginated table that turns into stacked cards on phones.
 *
 * Client mode (default): pass all rows; sorting, filtering and paging happen
 * here. Server mode: pass `total` (the API page's `total`) and `offset`, and
 * handle `pageChange` by refetching with `{ offset, limit }`. Rows stay in
 * the API's order and the headers are not sort buttons unless the API sorts
 * (`serverSort`): sorting one page of 50 rows would claim an order the other
 * pages do not follow.
 */
@Component({
  selector: 'app-data-table',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    NgTemplateOutlet,
    RouterLink,
    HelpTip,
    ValueText,
    StatusPill,
    SideTag,
    ModeStamp,
    EmptyState,
    ErrorState,
    TableToolbar,
    TickerName,
    TranslatePipe,
    WatchButton,
  ],
  templateUrl: './data-table.html',
  styleUrl: './data-table.scss',
  host: {
    '[class.compact]': "density() === 'compact'",
    '[class.phone-scroll]': "phone() === 'scroll'",
    '(keydown.escape)': 'closeDetail($event)',
  },
})
export class DataTable<T extends object> {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly uid = `dt${nextId++}`;
  private readonly address = tableAddress();
  protected readonly tickerHelp = inject(TICKER_HELP);

  readonly rows = input.required<readonly T[]>();
  readonly columns = input.required<readonly TableColumn<T>[]>();
  /** Names what the rows are, for screen readers (visually hidden). */
  readonly caption = input.required<string>();
  readonly rowKey = input<(row: T) => string>();
  /** The row's name for its Details button ("Details for Apple"); default the first column. */
  readonly rowLabel = input<(row: T) => string>();
  /** Rows per page; 0 shows all rows. */
  readonly pageSize = input(20);
  readonly initialSort = input<SortState | null>(null);
  /** Server mode: total rows across all pages. */
  readonly total = input<number | null>(null);
  /**
   * Server mode: the offset of the rows shown (the API page's `offset`). The
   * pager reads its page from it, so a table re-created after a load still
   * shows the right range.
   */
  readonly offset = input<number | null>(null);
  /** Server mode: the API sorts; headers become sort buttons that emit `sortChange`. */
  readonly serverSort = input(false);
  /** Older pages: the reason the list is empty. Prefer `empty`. */
  readonly emptyMessage = input('');
  /** What fills this list and why it is empty, with one action. */
  readonly empty = input<TableEmpty | null>(null);
  /** First load: skeleton rows in the table's shape. */
  readonly loading = input(false);
  /**
   * The next page is loading while these rows stay on screen: dims them and
   * shows a thin progress bar (see `keepLatest()`).
   */
  readonly busy = input(false);
  /** A failed load: the error band with Try again (`retry`). */
  readonly error = input<unknown>(null);
  readonly errorTitle = input(msg('Could not load this'));
  /** Shown, with the measure columns hidden, when every measure is zero. */
  readonly zeroNote = input<string | null>(null);
  /** Show "Same for every row" and drop empty columns (client mode, 3 rows or more). */
  readonly hoist = input(true);
  /** `auto` shows the filter bar over 20 rows or with a facet column. */
  readonly filter = input<'auto' | 'on' | 'off'>('auto');
  readonly density = input<'regular' | 'compact'>('regular');
  /** Phones: cards, or a scrolling grid with the first column sticky. */
  readonly phone = input<'cards' | 'scroll'>('cards');
  /** Remembers sort and filters in this browser. */
  readonly storageKey = input<string | null>(null);
  /** Row key kept first on page one whatever the sort (the best trial). */
  readonly pinned = input<string | null>(null);

  /** A Watch button after every ticker (REQ-UX-NAV-10). Off where the row is the watchlist. */
  readonly watch = input(true);
  /**
   * Keeps the sort, the page, the search and the filters in the address as
   * `?<key>-sort=`, `-page=`, `-q=` and `-<column>=` (REQ-UX-NAV-12). In
   * server mode the page belongs to the caller (`queryPage`).
   */
  readonly urlKey = input<string | null>(null);

  readonly pageChange = output<PageRequest>();
  readonly sortChange = output<SortState>();
  readonly filterChange = output<FilterState>();
  readonly retry = output<void>();
  readonly emptyAction = output<void>();

  protected readonly cells = contentChildren(TableCell);
  protected readonly detailDir = contentChild(RowDetail);
  protected readonly cellTemplates = computed(() => {
    const map = new Map<string, TemplateRef<TableCellContext<unknown>>>();
    for (const c of this.cells()) map.set(c.column(), c.template);
    return map;
  });

  private readonly stored = computed(() => readTableState(this.storageKey()));
  private readonly fromUrl = computed<TableAddress>(() => {
    const key = this.urlKey();
    return key ? this.address.read(key, this.columns()) : NO_ADDRESS;
  });
  protected readonly sort = linkedSignal<SortState | null>(
    () => this.fromUrl().sort ?? this.stored().sort ?? this.initialSort(),
  );
  protected readonly query = linkedSignal(() => this.fromUrl().query);
  protected readonly facetSel = linkedSignal<Record<string, string>>(() => {
    const facets = this.fromUrl().facets;
    return Object.keys(facets).length ? facets : (this.stored().facets ?? {});
  });
  protected readonly liveMessage = signal('');
  protected readonly openKey = signal<unknown>(null);

  protected readonly serverMode = computed(() => this.total() !== null);

  /** Columns that are the same, or empty, in every row (client mode). */
  protected readonly shape = computed(() => {
    if (this.serverMode() || !this.hoist()) return { hoisted: [], dropped: [] };
    return constantColumns(this.rows(), this.columns());
  });
  protected readonly zeroed = computed(
    () => !!this.zeroNote() && allZero(this.rows(), this.columns()),
  );
  /** While the zero note shows, the hidden measures stay out of this line too. */
  protected readonly hoisted = computed(() => {
    const zeroed = this.zeroed();
    return this.shape().hoisted.filter((c) => !(zeroed && c.measure));
  });

  /** Per column: one precision and a shared currency. */
  private readonly colCtx = computed(() => {
    const rows = this.rows();
    const map = new Map<string, { digits: number | null; headerCurrency: string | null }>();
    for (const col of this.columns()) {
      map.set(col.key, {
        digits: columnDigitsFor(rows, col),
        headerCurrency: rows.length >= HOIST_MIN_ROWS ? headerCurrency(rows, col) : null,
      });
    }
    return map;
  });

  private readonly removed = computed(() => {
    const out = new Set<string>();
    for (const c of this.shape().hoisted) out.add(c.key);
    for (const c of this.shape().dropped) out.add(c.key);
    if (this.zeroed()) for (const c of this.columns()) if (c.measure) out.add(c.key);
    return out;
  });

  /** Priority 3 columns: only in the row detail. */
  private readonly detailOnly = computed(() =>
    this.columns().filter((c, i) => priorityFor(c, i) === 3 && !this.removed().has(c.key)),
  );

  /** The row has a detail band on every screen size. */
  protected readonly fullDetail = computed(
    () => !!this.detailDir() || this.detailOnly().length > 0,
  );

  protected readonly placed = computed<PlacedColumn<T>[]>(() => {
    const removed = this.removed();
    const full = this.fullDetail();
    let labelled = 0;
    const out: PlacedColumn<T>[] = [];
    this.columns().forEach((col, i) => {
      const priority = priorityFor(col, i);
      if (priority === 3 || removed.has(col.key)) return;
      const isLabelled = !col.mobile || col.mobile === 'show';
      const cardExtra = isLabelled && ++labelled > CARD_FIELDS;
      out.push({
        col,
        priority,
        // Tablets keep the decision columns, the phone card's name, figure
        // and inline line, and any column marked `show`.
        tabletHide: full && priority === 2 && (!col.mobile || col.mobile === 'hide'),
        cardExtra,
      });
    });
    return out;
  });

  /** A Details toggle: always with a full detail, on phones only for card overflow. */
  protected readonly hasToggle = computed(
    () => this.fullDetail() || this.placed().some((p) => p.cardExtra),
  );

  protected readonly detailGroups = computed<DetailGroupOf<T>[]>(() => {
    const entries: DetailEntry<T>[] = [];
    const hoisted = new Set(this.hoisted().map((c) => c.key));
    const placed = new Map(this.placed().map((p) => [p.col.key, p]));
    const zeroHidden = this.zeroed();
    this.columns().forEach((col, i) => {
      const p = placed.get(col.key);
      const priority = priorityFor(col, i);
      if (priority === 1 && !p?.cardExtra) return;
      if (zeroHidden && col.measure) return;
      let only: DetailEntry<T>['only'] = null;
      if (p) {
        if (p.cardExtra) only = 'phone';
        else if (p.tabletHide) only = 'tablet';
        else return;
      } else if (!hoisted.has(col.key) && priority !== 3) {
        return;
      }
      const long = !!col.wrap || ((!col.format || col.format === 'text') && priority === 3);
      entries.push({ col, long, only });
    });
    const groups = new Map<string, DetailEntry<T>[]>();
    for (const e of entries) {
      const title = e.col.group ?? 'More';
      groups.set(title, [...(groups.get(title) ?? []), e]);
    }
    return [...groups.entries()]
      .map(([title, list]) => ({
        title,
        entries: [...list.filter((e) => e.long), ...list.filter((e) => !e.long)],
      }))
      .sort((a, b) => Number(b.entries[0]?.long ?? false) - Number(a.entries[0]?.long ?? false));
  });

  /** A table with its own name column does not repeat the name. */
  protected readonly namesTickers = computed(
    () => this.tickerHelp && !this.columns().some((c) => c.key === 'name'),
  );

  protected readonly facetCols = computed(() => this.columns().filter((c) => c.facet));

  // Server mode filters only when the page says it refetches on
  // `filterChange` (`filter="on"`): a search over one page would mislead.
  protected readonly showToolbar = computed(() => {
    const mode = this.filter();
    if (mode === 'off') return false;
    if (mode === 'on') return true;
    if (this.serverMode()) return false;
    if (this.facetGroups().length) return true;
    return this.rows().length > FILTER_ROWS;
  });

  protected readonly searchOn = computed(() =>
    this.filter() === 'on' ? true : !this.serverMode() && this.rows().length > FILTER_ROWS,
  );

  protected readonly facetGroups = computed<FacetGroup[]>(() => {
    const rows = this.rows();
    const sel = this.facetSel();
    return this.facetCols()
      .map((col) => ({
        key: col.key,
        label: col.label,
        selected: sel[col.key] ?? '',
        options: facetCounts(rows, col).map((o) => {
          const sample = rows.find((r) => String(rawValue(r, col)) === o.value) as T;
          return { ...o, label: this.cell(sample, col).text };
        }),
      }))
      .filter((g) => g.options.length > 1 || g.selected !== '');
  });

  protected readonly filteredRows = computed(() => {
    if (this.serverMode()) return this.rows();
    return filterRows(this.rows(), this.columns(), this.query(), this.facetSel());
  });

  protected readonly filtering = computed(
    () => !!this.query().trim() || Object.values(this.facetSel()).some((v) => !!v),
  );

  protected readonly sortedRows = computed(() => {
    let rows = this.filteredRows();
    const sort = this.sort();
    if (sort && !this.serverMode()) {
      const col = this.columns().find((c) => c.key === sort.key);
      if (col) {
        const factor = sort.dir === 'asc' ? 1 : -1;
        rows = [...rows].sort((a, b) => compare(rawValue(a, col), rawValue(b, col), factor));
      }
    }
    const pinned = this.pinned();
    const key = this.rowKey();
    if (pinned !== null && key) {
      const i = rows.findIndex((r) => key(r) === pinned);
      if (i > 0) rows = [rows[i], ...rows.slice(0, i), ...rows.slice(i + 1)];
    }
    return rows;
  });

  protected readonly page = linkedSignal<
    { rows: readonly T[]; offset: number | null; filtered: number; url: number },
    number
  >({
    source: () => ({
      rows: this.rows(),
      offset: this.offset(),
      filtered: this.filteredRows().length,
      url: this.fromUrl().page,
    }),
    // Client mode: new rows start from page one, but a refresh that brings
    // the same rows again (autoRefresh) keeps the page. Server mode: the page
    // comes from the offset when given, else it stays where it was.
    computation: ({ rows, offset, filtered, url }, prev) => {
      if (this.total() === null) {
        // The page of the address, kept while the first rows load.
        if (!rows.length) return url;
        if (!prev || !prev.source.rows.length || prev.source.url !== url) {
          return Math.min(url, this.lastPage(filtered));
        }
        return prev && prev.source.filtered === filtered && this.sameRows(prev.source.rows, rows)
          ? prev.value
          : 0;
      }
      const size = this.pageSize();
      if (offset !== null && size > 0) return Math.floor(offset / size);
      return prev ? prev.value : 0;
    },
  });

  protected readonly totalRows = computed(() => this.total() ?? this.filteredRows().length);
  protected readonly pageCount = computed(() => {
    const size = this.pageSize();
    return size > 0 ? Math.max(1, Math.ceil(this.totalRows() / size)) : 1;
  });

  protected readonly visibleRows = computed(() => {
    const size = this.pageSize();
    const rows = this.sortedRows();
    if (size <= 0 || this.total() !== null) return rows;
    const start = this.page() * size;
    return rows.slice(start, start + size);
  });

  protected readonly rangeLabel = computed(() => {
    const total = this.totalRows();
    const size = this.pageSize();
    if (total === 0) return t('None');
    if (size <= 0) return t('{total} in all', { total });
    const start = this.page() * size + 1;
    const end = Math.min(total, start + size - 1);
    return t('{start}–{end} of {total}', { start, end, total });
  });

  /** Nothing at all to show (before any filter). */
  protected readonly isEmpty = computed(
    () =>
      !this.loading() && this.totalRows() === 0 && !this.filtering() && this.rows().length === 0,
  );
  protected readonly emptyTitle = computed(() => this.empty()?.title ?? msg('Nothing here yet'));
  protected readonly emptyText = computed(
    () => this.empty()?.message ?? (this.emptyMessage() || null),
  );
  protected readonly skeleton = computed(() =>
    Array.from({ length: Math.min(5, this.pageSize() || 5) }, (_, i) => i),
  );
  protected readonly colSpan = computed(() => this.placed().length + (this.hasToggle() ? 1 : 0));

  /**
   * Each Details button's row name, unique on the page: the title, then the
   * row's other decision values ("AAA.US, Buy, 2026-12-06 19:49"), then its
   * position when two rows still read the same.
   */
  protected readonly toggleNames = computed(() => {
    const rows = this.visibleRows();
    const label = this.rowLabel();
    const placed = this.placed();
    const title = placed.find((p) => p.col.mobile === 'title')?.col ?? this.columns()[0];
    const others = placed.filter((p) => p.priority === 1 && p.col !== title).map((p) => p.col);
    const base = rows.map((row) => (label ? label(row) : title ? this.cell(row, title).text : ''));
    const names = rows.map((row, i) => {
      if (label) return base[i];
      const parts = [base[i]];
      for (const col of others) {
        if (base.filter((b) => b === base[i]).length < 2 && parts.length > 0) break;
        if (this.missing(row, col)) continue;
        const text = this.cell(row, col).text;
        if (text) parts.push(text);
        if (parts.length >= 3) break;
      }
      return parts.filter(Boolean).join(', ');
    });
    return names.map((name, i) =>
      names.filter((n) => n === name).length > 1 ? t('{name}, row {n}', { name, n: i + 1 }) : name,
    );
  });

  /** The number of the last page, from 0. */
  private lastPage(rows: number): number {
    const size = this.pageSize();
    return size > 0 ? Math.max(0, Math.ceil(rows / size) - 1) : 0;
  }

  constructor() {
    effect(() => {
      const key = this.urlKey();
      if (!key) return;
      const server = this.serverMode();
      const initial = this.initialSort();
      const sort = this.sort();
      const same = sort?.key === initial?.key && sort?.dir === initial?.dir;
      this.address.write(key, untracked(this.fromUrl), {
        // A remembered sort is always written, so the first one can come back.
        sort: (same && !this.storageKey()) || (server && !this.serverSort()) ? null : sort,
        page: server ? 0 : this.page(),
        query: this.query().trim(),
        facets: this.facetSel(),
      });
    });
    effect(() => {
      const key = this.storageKey();
      if (!key) return;
      const value: Stored = { sort: this.sort(), facets: this.facetSel() };
      // Blocked storage: the choice lasts for this visit.
      writeStored(`stonks.table.${key}`, value, STORED);
    });
  }

  protected cell(row: T, col: TableColumn<T>): CellText {
    const ctx = this.colCtx().get(col.key);
    return formatCell(rawValue(row, col), col, row, {
      digits: ctx?.digits,
      headerCurrency: ctx?.headerCurrency,
    });
  }

  /** A column kept in the table even when every row reads the same (sameness is news). */
  protected steady(col: TableColumn<T>): boolean {
    return (
      col.hoist === 'never' ||
      col.format === 'status' ||
      !!col.measure ||
      priorityFor(col, this.columns().indexOf(col)) === 1
    );
  }

  /** Words with figures ("1h ago"): the text face with tabular figures. */
  protected isTextFigure(col: TableColumn<T>): boolean {
    return isTextFigureFormat(col.format);
  }

  /** A word fallback in a figure column ("Not listed yet") reads as a word. */
  protected isWord(text: string | null | undefined): boolean {
    return isWordText(text);
  }

  protected isNumeric(col: TableColumn<T>): boolean {
    return isNumericFormat(col.format);
  }

  /** Numbers, dates and times are set in the mono figure face. */
  protected isFigure(col: TableColumn<T>): boolean {
    return isFigureFormat(col.format);
  }

  /** Plain ticker cells get the shared `.ticker` face; templates set their own. */
  protected isTickerCell(col: TableColumn<T>): boolean {
    return (
      (col.ticker ?? (col.key === 'ticker' || col.format === 'ticker')) &&
      !this.cellTemplates().has(col.key)
    );
  }

  /** The ticker a cell is about, when its column is one (REQ-UX-COPY-9). */
  protected tickerOf(row: T, col: TableColumn<T>): string | null {
    if (!(col.ticker ?? (col.key === 'ticker' || col.format === 'ticker'))) return null;
    const value = rawValue(row, col);
    return typeof value === 'string' && value ? value : null;
  }

  protected alignEnd(col: TableColumn<T>): boolean {
    return (col.align ?? (this.isNumeric(col) ? 'end' : 'start')) === 'end';
  }

  protected helpTerm(col: TableColumn<T>): string | null {
    return col.help === false ? null : (col.help ?? col.label);
  }

  /** The header's second line: the column's unit, or its shared currency. */
  protected sub(col: TableColumn<T>): string | null {
    if (col.sub) return col.sub;
    const ccy = this.colCtx().get(col.key)?.headerCurrency;
    return ccy ? currencyLabel(ccy) : null;
  }

  /** The label a phone card shows (the header, with its unit, is hidden there). */
  protected cardLabel(col: TableColumn<T>): string {
    const ccy = this.colCtx().get(col.key)?.headerCurrency;
    return ccy ? `${t(col.label)} (${currencyLabel(ccy)})` : t(col.label);
  }

  protected sortable(col: TableColumn<T>): boolean {
    if (col.sortable === false) return false;
    return !this.serverMode() || this.serverSort();
  }

  protected ariaSort(col: TableColumn<T>): 'ascending' | 'descending' | null {
    if (this.serverMode() && !this.serverSort()) return null;
    const sort = this.sort();
    if (!sort || sort.key !== col.key) return null;
    return sort.dir === 'asc' ? 'ascending' : 'descending';
  }

  protected toggleSort(col: TableColumn<T>): void {
    const current = this.sort();
    // Numbers and times sort high (newest) first; text A to Z first.
    const first: SortState['dir'] =
      this.isNumeric(col) || TIME_FORMATS.has(col.format ?? '') || col.format === 'duration'
        ? 'desc'
        : 'asc';
    const dir: SortState['dir'] =
      current?.key === col.key ? (current.dir === 'asc' ? 'desc' : 'asc') : first;
    const next = { key: col.key, dir };
    this.sort.set(next);
    if (this.serverMode()) this.sortChange.emit(next);
    this.liveMessage.set(
      t('Sorted by {column}, {order}', { column: t(col.label), order: t(sortWords(col, dir)) }),
    );
  }

  protected setQuery(query: string): void {
    this.query.set(query);
    this.announceFilter();
  }

  protected setFacet(change: { key: string; value: string }): void {
    this.facetSel.update((sel) => ({ ...sel, [change.key]: change.value }));
    this.announceFilter();
  }

  protected clearFilters(): void {
    this.query.set('');
    this.facetSel.set({});
    this.announceFilter();
  }

  private announceFilter(): void {
    if (this.serverMode()) {
      this.filterChange.emit({ query: this.query(), facets: this.facetSel() });
    }
  }

  protected goTo(page: number): void {
    const next = Math.min(Math.max(0, page), this.pageCount() - 1);
    if (next === this.page()) return;
    this.page.set(next);
    const size = this.pageSize();
    this.pageChange.emit({ offset: next * size, limit: size });
  }

  protected tone(row: T, col: TableColumn<T>): string {
    if (!col.tone) return '';
    const value = rawValue(row, col);
    return typeof value === 'number' ? (value > 0 ? 'gain' : value < 0 ? 'loss' : '') : '';
  }

  protected modeLive(row: T, col: TableColumn<T>): boolean {
    return col.live ? col.live(row) : rawValue(row, col) === 'live';
  }

  protected raw(row: T, col: TableColumn<T>): CellValue {
    return rawValue(row, col);
  }

  protected missing(row: T, col: TableColumn<T>): boolean {
    return isMissing(rawValue(row, col));
  }

  /** The column's reason word for an empty cell, if it gives one. */
  protected missingWord(row: T, col: TableColumn<T>): string | null {
    const m = col.missing;
    if (!m) return null;
    return typeof m === 'function' ? m(row) : m;
  }

  protected trackRow = (index: number, row: T): unknown => this.rowKey()?.(row) ?? row;

  // Row detail -------------------------------------------------------------

  protected detailId(index: number): string {
    return `${this.uid}-detail-${index}`;
  }

  protected toggleId(index: number): string {
    return `${this.uid}-toggle-${index}`;
  }

  protected isOpen(row: T, index: number): boolean {
    return this.openKey() !== null && this.openKey() === this.trackRow(index, row);
  }

  protected toggleDetail(row: T, index: number): void {
    const key = this.trackRow(index, row);
    this.openKey.set(this.openKey() === key ? null : key);
  }

  protected closeDetail(event: Event): void {
    if (this.openKey() === null) return;
    // Esc in the filter field clears the field; it leaves the open row be.
    const target = event.target as Element | null;
    if (target?.closest?.('app-table-toolbar')) return;
    const open = this.host.nativeElement.querySelector<HTMLButtonElement>(
      'button.row-toggle[aria-expanded="true"]',
    );
    this.openKey.set(null);
    event.stopPropagation();
    open?.focus();
  }

  protected rowName(index: number): string {
    return this.toggleNames()[index] ?? '';
  }

  /** The same rows reloaded: as many, with the same keys when rows have one. */
  private sameRows(before: readonly T[], after: readonly T[]): boolean {
    if (before.length !== after.length) return false;
    const key = untracked(this.rowKey);
    if (!key) return true;
    const keys = new Set(before.map(key));
    return after.every((row) => keys.has(key(row)));
  }
}

function sortWords<T>(col: TableColumn<T>, dir: SortState['dir']): string {
  if (TIME_FORMATS.has(col.format ?? ''))
    return dir === 'desc' ? msg('newest first') : msg('oldest first');
  if (isNumericFormat(col.format) || col.format === 'duration') {
    return dir === 'desc' ? msg('high to low') : msg('low to high');
  }
  return dir === 'asc' ? msg('A to Z') : msg('Z to A');
}

/** `factor` is 1 for ascending, -1 for descending. Missing values go last either way. */
function compare(a: CellValue, b: CellValue, factor: number): number {
  const aMissing = a === null || a === undefined || a === '';
  const bMissing = b === null || b === undefined || b === '';
  if (aMissing || bMissing) return aMissing === bMissing ? 0 : aMissing ? 1 : -1;
  if (typeof a === 'number' && typeof b === 'number') return factor * (a - b);
  if (typeof a === 'boolean' && typeof b === 'boolean') return factor * (Number(a) - Number(b));
  return (
    factor * String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' })
  );
}
