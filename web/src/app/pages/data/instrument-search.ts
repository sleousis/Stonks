import {
  ChangeDetectionStrategy,
  Component,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';

import { queryPage } from '../../core/router/url-state';
import type { InstrumentView, ListInstrumentsData } from '../../api/models';
import { MarketService } from '../../api/market.service';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepRows, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { assetClassLabel, exchangeLabel, instrumentClassLabel } from './data-labels';
import { EmptyDataHints } from './empty-data';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';

type AssetClass = NonNullable<NonNullable<ListInstrumentsData['query']>['asset_class']>;

export const ASSET_CLASSES: readonly AssetClass[] = ['equity', 'crypto', 'commodity', 'bond'];
const PAGE_SIZE = 10;

/**
 * The instruments we hold, by asset class. Find one by ticker or name with
 * the shared ticker field (never a plain text box): picking it selects it
 * for the page and narrows the list to it.
 */
@Component({
  selector: 'app-instrument-search',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    DataTable,
    TableCell,
    LoadingState,
    EmptyState,
    ErrorState,
    RefreshNote,
    TickerInput,
  ],
  styleUrls: ['./data-shared.scss'],
  template: `
    <section class="page-section section-flush" aria-labelledby="search-title">
      <div class="section-head">
        <h2 id="search-title">
          {{ 'Instruments' | t }}
          @if (page(); as found) {
            <span class="count num"
              >{{ found.total }} <span class="visually-hidden">{{ 'found' | t }}</span></span
            >
          }
        </h2>
      </div>
      <div class="filters" role="search">
        <app-ticker-input
          [label]="'Ticker or name' | t"
          idPrefix="instrument-q"
          [single]="true"
          [allowSave]="false"
          [tickers]="q() ? [q()] : []"
          (tickersChange)="find($event[0] ?? '')"
        />
        <div class="field">
          <label for="instrument-class">{{ 'Asset class' | t }}</label>
          <select
            id="instrument-class"
            class="input"
            [value]="assetClass()"
            (change)="setClass($any($event.target).value)"
          >
            <option value="">{{ 'All classes' | t }}</option>
            @for (c of assetClasses; track c) {
              <option [value]="c">{{ classLabel(c) }}</option>
            }
          </select>
        </div>
      </div>
      @let p = page();
      @if (p && list.error()) {
        <app-refresh-note [at]="readAt()" (retry)="list.reload()" />
      }
      @if (p ? null : list.error(); as err) {
        <app-error-state
          [title]="'Could not search instruments' | t"
          [error]="err"
          (retry)="list.reload()"
        />
      } @else if (!p) {
        <app-loading-state [label]="'Searching instruments' | t" [rows]="5" />
      } @else if (p.items.length === 0) {
        <app-empty-state
          [title]="q() || assetClass() ? ('No instruments match' | t) : ('No instruments yet' | t)"
          [message]="
            q() || assetClass()
              ? ('Try a shorter search or another asset class.' | t)
              : (hints.firstLoad() | t)
          "
        />
      } @else {
        <app-data-table
          [caption]="'Instruments we hold data for. Choose one to see its coverage and prices' | t"
          [rows]="p.items"
          [columns]="columns"
          [rowKey]="key"
          [total]="p.total"
          [offset]="p.offset"
          [busy]="list.isLoading()"
          [pageSize]="pageSize"
          (pageChange)="offset.set($event.offset)"
        >
          <ng-template appCell="id" [appCellOf]="p.items" let-row>
            <button
              type="button"
              class="pick ticker"
              [attr.aria-pressed]="selected() === row.id"
              [attr.aria-label]="'Show {ticker}' | t: { ticker: row.id }"
              (click)="picked.emit(row.id)"
            >
              {{ row.id }}
            </button>
          </ng-template>
          <ng-template appCell="name" [appCellOf]="p.items" let-row>
            <span class="name">{{ row.name || row.id }}</span>
            <span class="name-meta">{{ meta(row) }}</span>
          </ng-template>
        </app-data-table>
      }
    </section>
  `,
})
export class InstrumentSearch {
  private readonly market = inject(MarketService);

  /** The page's current ticker (highlighted in the list). */
  readonly selected = input<string | null>(null);
  readonly picked = output<string>();

  protected readonly hints = inject(EmptyDataHints);
  protected readonly assetClasses = ASSET_CLASSES;
  protected readonly classLabel = assetClassLabel;
  protected readonly pageSize = PAGE_SIZE;
  protected readonly q = signal('');
  protected readonly assetClass = signal<AssetClass | ''>('');
  protected readonly offset = queryPage('search-page', PAGE_SIZE);

  protected readonly list = resource({
    params: () => ({
      q: this.q() || undefined,
      asset_class: this.assetClass() || undefined,
      limit: PAGE_SIZE,
      offset: this.offset(),
    }),
    loader: ({ params }) => this.market.instruments(params),
  });

  constructor() {
    // The page shows its first view once this is read too.
    inject(FirstView, { optional: true })?.wait(this.list);
  }
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly page = keepRows(this.list, () => `${this.q()}|${this.assetClass()}`);
  protected readonly readAt = loadedAt(this.list);

  protected readonly columns: TableColumn<InstrumentView>[] = [
    { key: 'id', label: msg('Ticker'), mobile: 'title', ticker: true },
    { key: 'name', label: msg('Name'), wrap: true, mobile: 'inline' },
  ];
  /** "Stocks, US": the class and exchange under the name. */
  protected readonly meta = (r: InstrumentView) =>
    [...new Set([instrumentClassLabel(r), exchangeLabel(r.exchange)].filter(Boolean))].join(', ');
  protected readonly key = (r: InstrumentView) => r.id;

  /** A ticker picked in the field: show it on the page and in the list; none lists all. */
  protected find(ticker: string): void {
    this.q.set(ticker);
    this.offset.set(0);
    if (ticker) this.picked.emit(ticker);
  }

  protected setClass(value: string): void {
    this.assetClass.set(ASSET_CLASSES.includes(value as AssetClass) ? (value as AssetClass) : '');
    this.offset.set(0);
  }

  reload(): void {
    this.list.reload();
  }
}
