import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { queryPage } from '../../core/router/url-state';
import { CashFlowsService } from '../../api/cash-flows.service';
import type { BookChange, BooksEntryView } from '../../api/models';
import {
  MONEY_MASK,
  formatDate,
  formatNumber,
  humanizeTag,
  moneyHidden,
} from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { privateText } from '../../core/privacy/amounts';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { BookStamp } from '../../shared/ui/book-stamp';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { InsightsNav } from './insights-nav';

const PAGE = 25;

const ACTIONS: Record<string, string> = {
  'cash_flow.deposit': msg('Deposit recorded'),
  'cash_flow.withdrawal': msg('Withdrawal recorded'),
  'cash_flow.reversal': msg('Entry corrected'),
  'tax_settings.update': msg('Tax settings changed'),
  'tax_lot_picks.set': msg('Lots picked for a sale'),
  'tax_year.rebuild': msg('Tax year made again with newer data'),
  'statement.import': msg('Statement imported'),
  'statement.undo': msg('Import undone'),
  'statement.map_symbol': msg('Statement symbol matched'),
};

const FIELDS: Record<string, string> = {
  amount: msg('Amount'),
  flow_date: msg('Date'),
  reverses: msg('Takes back'),
  original_amount: msg('Paid in'),
  original_currency: msg('Currency'),
  fx_rate: msg('Exchange rate'),
  base_currency: msg('Base currency'),
  jurisdiction: msg('Where you file'),
  lot_method: msg('Lot method'),
  wash_sales: msg('Wash sales'),
  domicile: msg('Cyprus domicile'),
  picks: msg('Lots'),
  rows_added: msg('Rows added'),
  rows_removed: msg('Rows removed'),
  filename: msg('File'),
  preset: msg('Preset'),
  ticker: msg('Ticker'),
  rows: msg('Rows'),
  year: msg('Tax year'),
  data_known_at: msg('Data as of'),
  corporate_actions: msg('Corporate actions'),
  confirmed_effects: msg('Also changed'),
};

/** Row numbers of the store: they mean nothing to a reader (REQ-BOOKS-AUD-4). */
const HIDDEN_FIELDS: ReadonlySet<string> = new Set(['id']);

/** Fields that hold a money amount as a bare number. */
const MONEY_FIELDS: ReadonlySet<string> = new Set(['amount', 'original_amount']);
const DATE_FIELDS: ReadonlySet<string> = new Set(['flow_date']);

/** Stored choices in the words the tax settings and the cash flow form use. */
const VALUES: Readonly<Record<string, string>> = {
  fifo: msg('Oldest first (FIFO)'),
  specific: msg('Specific lots'),
  deposit: msg('deposit'),
  withdrawal: msg('withdrawal'),
  yes: msg('yes'),
  no: msg('no'),
};

const isNumber = (v: string) => /^-?\d+(\.\d+)?$/.test(v);

export function actionText(action: string): string {
  return ACTIONS[action] ? t(ACTIONS[action]) : humanizeTag(action.replaceAll('.', ' '));
}

/** One stored value in words: a taken back entry, picked lots, a date or an amount. */
function valueText(field: string, v: string): string {
  if (field === 'reverses') {
    const m = /kind (\w+), amount (-?[\d.]+), flow_date (\S+)/.exec(v);
    if (m) {
      return t('the {kind} of {amount} on {date}', {
        kind: t(VALUES[m[1]] ?? m[1]),
        amount: moneyHidden() ? MONEY_MASK : formatNumber(Number(m[2])),
        date: formatDate(m[3]),
      });
    }
  }
  if (field === 'picks') {
    return v.replace(/buy_fill_id (\d+), quantity ([\d.]+)/g, (_, fill: string, n: string) =>
      t('{n} from buy {fill}', { n: formatNumber(Number(n)), fill }),
    );
  }
  if (field === 'confirmed_effects') {
    return v
      .split('; ')
      .map((e) => /message (.*?)(?:, import_id .*)?$/.exec(e)?.[1] ?? e)
      .join(' ');
  }
  // An amount has no currency beside it here, so it is masked by its field (REQ-BOOKS-X-10).
  if (MONEY_FIELDS.has(field) && moneyHidden()) return MONEY_MASK;
  if (DATE_FIELDS.has(field)) return formatDate(v);
  if (MONEY_FIELDS.has(field) && isNumber(v)) return formatNumber(Number(v));
  return VALUES[v] ? t(VALUES[v]) : privateText(v);
}

/** "Lot method: Oldest first (FIFO), now Specific lots", or "Amount: 500" when nothing stood there before. */
export function changeText(c: BookChange): string {
  const field = FIELDS[c.field] ? t(FIELDS[c.field]) : humanizeTag(c.field);
  const none = t('none');
  const shown = (v: string | null | undefined) => (v == null ? none : valueText(c.field, v));
  if (c.old == null) return `${field}: ${shown(c.new)}`;
  return t('{field}: {old}, now {new}', { field, old: shown(c.old), new: shown(c.new) });
}

/** Every value of an entry a reader can use, in one line. */
export function changesText(changes: readonly BookChange[]): string {
  return changes
    .filter((c) => !HIDDEN_FIELDS.has(c.field))
    .map(changeText)
    .join('. ');
}

/**
 * Everything that changed the picked portfolio's books (REQ-BOOKS-AUD-1):
 * deposits, withdrawals, corrections, tax settings, lot picks, statement
 * imports and undos, newest first, with who did it, when, and the values
 * before and after. It is read from the audit log, so nothing here can be
 * edited.
 */
@Component({
  selector: 'app-books-history-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BookStamp,
    TranslatePipe,
    PageHeader,
    InsightsNav,
    NoBook,
    DataTable,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  template: `
    <app-page-header
      [title]="'Books history' | t"
      [description]="
        'Who changed the books of this portfolio, when, and what stood there before.' | t
      "
    >
      <app-book-stamp stamp />
    </app-page-header>
    <app-insights-nav />

    @if (book() === 'none') {
      <app-no-book
        importCsv
        [message]="'Changes to your books show here once you have a portfolio.' | t"
      />
    } @else {
      @let p = page();
      @if (history.error(); as err) {
        <app-error-state
          [title]="'Could not load the books history' | t"
          [error]="err"
          (retry)="history.reload()"
        />
      } @else if (!p) {
        <app-loading-state [label]="'Loading the books history' | t" [rows]="6" />
      } @else if (p.total === 0) {
        <app-empty-state
          [title]="'No changes yet' | t"
          [message]="
            'Deposits, corrections, tax settings, lot picks and statement imports are listed here as they happen.'
              | t
          "
        />
      } @else {
        <app-data-table
          [caption]="'Changes to the books, newest first' | t"
          [rows]="p.items"
          [columns]="columns"
          [rowKey]="rowKey"
          [total]="p.total > p.items.length ? p.total : null"
          [offset]="p.offset"
          [pageSize]="pageSize"
          [busy]="history.isLoading()"
          (pageChange)="offset.set($event.offset)"
        />
      }
    }
  `,
})
export class BooksHistoryPage {
  private readonly api = inject(CashFlowsService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly book = computed(() => bookState(this.ctx));
  private readonly portfolioId = computed(() =>
    this.book() === 'ready' ? (this.ctx.current()?.id ?? null) : null,
  );
  protected readonly pageSize = PAGE;
  protected readonly offset = queryPage('page', PAGE, () => this.portfolioId());
  protected readonly history = resource({
    params: () => {
      const id = this.portfolioId();
      return id ? { id, offset: this.offset() } : undefined;
    },
    loader: ({ params }) => this.api.history(params.id, { limit: PAGE, offset: params.offset }),
  });
  protected readonly page = keepLatest(this.history);

  protected readonly rowKey = (e: BooksEntryView) => String(e.id);
  protected readonly columns: TableColumn<BooksEntryView>[] = [
    {
      key: 'action',
      label: msg('Change'),
      mobile: 'title',
      priority: 1,
      hoist: 'never',
      value: (e) => actionText(e.action),
    },
    {
      key: 'changes',
      label: msg('Before and after'),
      priority: 1,
      mobile: 'inline',
      wrap: true,
      hoist: 'never',
      sortable: false,
      value: (e) => changesText(e.changes),
    },
    { key: 'actor_name', label: msg('Who'), hoist: 'never' },
    { key: 'at', label: msg('When'), format: 'datetime', priority: 1, hoist: 'never' },
  ];
}
