import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
} from '@angular/core';

import { CashFlowsService } from '../../api/cash-flows.service';
import type { BookChange, BooksEntryView } from '../../api/models';
import { MONEY_MASK, humanizeTag, moneyHidden } from '../../core/format/format';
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
  'statement.import': msg('Statement imported'),
  'statement.undo': msg('Import undone'),
  'statement.map_symbol': msg('Statement symbol matched'),
};

const FIELDS: Record<string, string> = {
  id: msg('Entry'),
  amount: msg('Amount'),
  flow_date: msg('Date'),
  reverses: msg('Takes back'),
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
};

/** Fields that hold a money amount as a bare number. */
const MONEY_FIELDS: ReadonlySet<string> = new Set(['amount']);

export function actionText(action: string): string {
  return ACTIONS[action] ? t(ACTIONS[action]) : humanizeTag(action);
}

/** "Lot method: fifo, now hifo", or "Amount: 500" when nothing stood there before. */
export function changeText(c: BookChange): string {
  const field = FIELDS[c.field] ? t(FIELDS[c.field]) : humanizeTag(c.field);
  const none = t('none');
  // An amount has no currency beside it here, so it is masked by its field (REQ-BOOKS-X-10).
  const shown = (v: string | null | undefined) =>
    v == null ? none : MONEY_FIELDS.has(c.field) && moneyHidden() ? MONEY_MASK : privateText(v);
  if (c.old == null) return `${field}: ${shown(c.new)}`;
  return t('{field}: {old}, now {new}', { field, old: shown(c.old), new: shown(c.new) });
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
  protected readonly offset = linkedSignal({
    source: () => this.portfolioId(),
    computation: () => 0,
  });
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
      value: (e) => e.changes.map(changeText).join('. '),
    },
    { key: 'actor_name', label: msg('Who'), hoist: 'never' },
    { key: 'at', label: msg('When'), format: 'datetime', priority: 1, hoist: 'never' },
  ];
}
