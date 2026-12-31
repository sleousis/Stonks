import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import type {
  AnalystEstimate,
  AnalystRatings,
  CompanyHolder,
  InsiderTrade,
} from '../../api/generated/types.gen';
import { MarketService } from '../../api/market.service';
import { formatDate, formatMoney, formatNumber, isoDay } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DataTable, TableCell } from '../../shared/ui/data-table/data-table';
import type { TableColumn } from '../../shared/ui/data-table/table-types';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { statementTable } from './company-figures-view';

type Statement = 'income_statement' | 'balance_sheet' | 'cash_flow_statement';
type View = 'accounts' | 'insiders' | 'analysts' | 'holders';

/** What an insider did, in words (the `kind` of the API). */
const TRADE_WORDS: Record<InsiderTrade['kind'], string> = {
  purchase: msg('Bought shares'),
  sale: msg('Sold shares'),
  award: msg('Given as pay'),
  option_exercise: msg('Used options'),
  tax_payment: msg('Kept back for tax'),
  gift: msg('Gift'),
  return: msg('Returned to the company'),
  other: msg('Other'),
};
const ROLE_WORDS: Record<string, string> = {
  officer: msg('Officer'),
  director: msg('Director'),
  officer_and_director: msg('Officer and director'),
  ten_percent_owner: msg('Owns over 10%'),
};
const PERIOD_WORDS: Record<AnalystEstimate['period'], string> = {
  prior_year: msg('Last year'),
  prior_quarter: msg('Last quarter'),
  current_quarter: msg('This quarter'),
  next_quarter: msg('Next quarter'),
  current_year: msg('This year'),
  next_year: msg('Next year'),
};

/**
 * What Stonks holds about the company behind a ticker: its accounts,
 * insider trades, analysts and largest holders, each with its dates and
 * source (REQ-UNIV-MKT-14). With a day picked, everything reads as known on
 * that day. Each view loads when it is opened. A coin or a commodity has no
 * company, so the section is not there.
 */
@Component({
  selector: 'app-company-figures',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DataTable,
    TableCell,
    PageTabs,
    Segmented,
    LoadingState,
    ErrorState,
    EmptyState,
    TranslatePipe,
  ],
  template: `
    @if (!hidden()) {
      <section class="page-section" aria-labelledby="company-title">
        <header class="section-head">
          <h2 id="company-title">{{ 'The company in figures' | t }}</h2>
          <div class="known">
            <label for="company-day">{{ 'As known on' | t }}</label>
            <input
              id="company-day"
              class="input num"
              type="date"
              [min]="firstDay"
              [max]="today"
              [value]="day()"
              (change)="pickDay($any($event.target))"
            />
            @if (day()) {
              <button type="button" class="btn" (click)="day.set('')">{{ 'Show now' | t }}</button>
            }
          </div>
        </header>
        <div class="section-body">
          <app-page-tabs
            #tabs
            idPrefix="company"
            [label]="'The company in figures' | t"
            [tabs]="views"
            [selected]="view()"
            (selectedChange)="view.set($any($event))"
          />
          <div
            role="tabpanel"
            [id]="tabs.panelId(view())"
            [attr.aria-labelledby]="tabs.tabId(view())"
          >
            @if (day()) {
              <p class="hint">
                {{
                  'What was known on {date}. Later reports and corrections are left out.'
                    | t: { date: date(day()) }
                }}
              </p>
            }
            @switch (view()) {
              @case ('accounts') {
                <div class="controls">
                  <app-segmented
                    [label]="'Statement' | t"
                    [options]="statements"
                    [(value)]="statement"
                  />
                  <app-segmented
                    [label]="'Period' | t"
                    [options]="frequencies"
                    [(value)]="frequency"
                  />
                </div>
              }
            }
            @if (current().error(); as err) {
              <app-error-state
                [title]="'Could not load the company figures' | t"
                [error]="err"
                (retry)="current().reload()"
              />
            } @else if (!current().hasValue()) {
              <app-loading-state [label]="'Loading the company figures' | t" [rows]="6" />
            } @else if (current().value()?.missing; as why) {
              <app-empty-state
                [compact]="true"
                [title]="
                  why === 'not_known_then'
                    ? ('Nothing was known on {date}' | t: { date: date(day()) })
                    : ('Nothing stored for {ticker} yet' | t: { ticker: ticker() })
                "
                [message]="
                  why === 'not_known_then'
                    ? ('Stonks holds figures from later days. Pick a later day to see them.' | t)
                    : ('These figures come with a data update that covers companies. Some companies have none.'
                      | t)
                "
              />
            } @else {
              @switch (view()) {
                @case ('accounts') {
                  @if (table(); as s) {
                    @if (s.doubted.length) {
                      <div class="callout" data-tone="warn">
                        <p class="callout-title">{{ 'Read these with care' | t }}</p>
                        <p>
                          {{
                            'The figures for {dates} do not add up in our latest checks.'
                              | t: { dates: dates(s.doubted) }
                          }}
                        </p>
                      </div>
                    }
                    @if (s.unit) {
                      <p class="hint unit">{{ s.unit }}</p>
                    }
                    <div
                      class="table-scroll"
                      tabindex="0"
                      role="region"
                      [attr.aria-label]="'Accounts of {ticker}' | t: { ticker: ticker() }"
                    >
                      <table class="table accounts">
                        <caption class="visually-hidden">
                          {{
                            'Accounts of {ticker}' | t: { ticker: ticker() }
                          }}
                        </caption>
                        <thead>
                          <tr>
                            <th scope="col">{{ 'Period ending' | t }}</th>
                            @for (c of s.columns; track c.end) {
                              <th scope="col" class="end num">
                                {{ date(c.end) }}{{ c.currency ? ' ' + c.currency : '' }}
                              </th>
                            }
                          </tr>
                        </thead>
                        <tbody>
                          @for (r of s.rows; track r.line) {
                            <tr>
                              <th scope="row">{{ r.label | t }}</th>
                              @for (c of r.cells; track $index) {
                                <td class="num">{{ c }}</td>
                              }
                            </tr>
                          }
                        </tbody>
                        <tfoot>
                          <tr>
                            <th scope="row">{{ 'Reported on' | t }}</th>
                            @for (c of s.columns; track c.end) {
                              <td class="end" [class.num]="c.filed">
                                {{ c.filed ? date(c.filed) : ('Not given' | t) }}
                              </td>
                            }
                          </tr>
                          <tr>
                            <th scope="row">{{ 'Source' | t }}</th>
                            @for (c of s.columns; track c.end) {
                              <td class="end">{{ c.source | t }}</td>
                            }
                          </tr>
                        </tfoot>
                      </table>
                    </div>
                    <p class="hint">
                      @if (s.late) {
                        {{
                          'Some were loaded after the day they were reported, so they may hold later corrections.'
                            | t
                        }}
                      }
                      @if (s.undated) {
                        {{ 'Where no report day is given, the source did not say.' | t }}
                      }
                    </p>
                  }
                }
                @case ('insiders') {
                  <p class="summary">{{ insiderSummary() }}</p>
                  <app-data-table
                    [caption]="'Insider trades in {ticker}' | t: { ticker: ticker() }"
                    [rows]="trades()"
                    urlKey="insiders"
                    [columns]="tradeColumns"
                    [pageSize]="10"
                  >
                    <ng-template appCell="url" [appCellOf]="trades()" let-r>
                      @if (r.url) {
                        <a
                          class="table-link"
                          [href]="r.url"
                          target="_blank"
                          rel="noopener noreferrer"
                          >{{ 'Open' | t
                          }}<span class="visually-hidden">
                            {{ '(opens in a new tab)' | t }}</span
                          ></a
                        >
                      }
                    </ng-template>
                  </app-data-table>
                  <p class="hint">
                    {{
                      'Officers, directors and large owners report their trades a few days later. Only shares bought or sold were traded in the market.'
                        | t
                    }}
                    @if (insiders.value()!.total! > trades().length) {
                      {{
                        'The newest {n} of {total} are shown.'
                          | t: { n: trades().length, total: insiders.value()!.total! }
                      }}
                    }
                  </p>
                }
                @case ('analysts') {
                  @if (analysts.value()!.ratings!.length) {
                    <h3>{{ 'Ratings and price target' | t }}</h3>
                    <app-data-table
                      [caption]="'Analyst ratings of {ticker}' | t: { ticker: ticker() }"
                      [rows]="analysts.value()!.ratings!"
                      urlKey="ratings"
                      [columns]="ratingColumns"
                      [hoist]="false"
                    />
                  }
                  @if (analysts.value()!.estimates!.length) {
                    <h3>{{ 'Estimates' | t }}</h3>
                    <app-data-table
                      [caption]="'Analyst estimates for {ticker}' | t: { ticker: ticker() }"
                      [rows]="analysts.value()!.estimates!"
                      urlKey="estimates"
                      [columns]="estimateColumns"
                      [hoist]="false"
                    />
                  }
                  <p class="hint">
                    {{
                      'Each row holds from the day Stonks first saw it. The source does not name the currency of the estimates. These are opinions, not advice.'
                        | t
                    }}
                  </p>
                }
                @case ('holders') {
                  <app-data-table
                    [caption]="'Largest holders of {ticker}' | t: { ticker: ticker() }"
                    [rows]="holders.value()!.holders!"
                    urlKey="holders"
                    [columns]="holderColumns"
                    [pageSize]="10"
                  />
                  <p class="hint">
                    {{
                      'Holders report weeks after the period ends, so they may have bought or sold since. The data provider gives only the largest ones.'
                        | t
                    }}
                    @if (day()) {
                      {{
                        'Such reports are due 45 days after the period for institutions and 60 for funds. The day each one came out is not stored, so on a past day they count from then.'
                          | t
                      }}
                    }
                  </p>
                }
              }
            }
          </div>
        </div>
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    .known {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .known label {
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
    .known .input {
      width: auto;
    }
    .controls {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-3);
      margin-bottom: var(--space-4);
    }
    .callout {
      margin-bottom: var(--space-4);
    }
    .hint,
    .summary {
      max-width: 68ch;
    }
    .hint {
      margin: var(--space-3) 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .unit {
      margin: 0 0 var(--space-2);
    }
    .summary {
      margin: 0 0 var(--space-4);
    }
    h3 {
      margin: var(--space-5) 0 var(--space-2);
      font-size: var(--text-md);
    }
    .accounts tbody th,
    .accounts tfoot th {
      height: var(--row-h);
      color: var(--ink);
      font-size: var(--text-md);
      white-space: normal;
    }
    .accounts tfoot th,
    .accounts tfoot td {
      height: 36px;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    /* The line names stay in place while the periods scroll under them. */
    .accounts th:first-child {
      position: sticky;
      left: 0;
      z-index: var(--z-raised);
      max-width: 16rem;
      background: var(--bg);
    }
    .accounts tbody tr:hover th:first-child {
      background: var(--sunk);
    }
    .table-scroll {
      mask-image: linear-gradient(to right, var(--ink) calc(100% - var(--edge-end)), transparent);
    }
    @include bp.phone {
      .known {
        width: 100%;
      }
      .known .input {
        flex: 1;
      }
      .accounts th:first-child {
        max-width: 8.5rem;
      }
      app-segmented {
        width: 100%;
      }
    }
  `,
})
export class CompanyFigures {
  readonly ticker = input.required<string>();
  private readonly api = inject(MarketService);

  protected readonly today = isoDay();
  /** A year half typed (0002) is no day yet. */
  protected readonly firstDay = '1900-01-01';
  /** The day the figures are read for, '' for now. */
  protected readonly day = signal('');
  protected readonly view = signal<View>('accounts');
  protected readonly statement = signal<Statement>('income_statement');
  protected readonly frequency = signal<'A' | 'Q'>('A');

  protected readonly views: PageTab[] = [
    { id: 'accounts', label: msg('Financial accounts') },
    { id: 'insiders', label: msg('Insider trades') },
    { id: 'analysts', label: msg('Analysts') },
    { id: 'holders', label: msg('Holders') },
  ];
  protected readonly statements: SegmentOption<Statement>[] = [
    { value: 'income_statement', label: msg('Income statement') },
    { value: 'balance_sheet', label: msg('Balance sheet') },
    { value: 'cash_flow_statement', label: msg('Cash flow') },
  ];
  protected readonly frequencies: SegmentOption<'A' | 'Q'>[] = [
    { value: 'A', label: msg('Years') },
    { value: 'Q', label: msg('Quarters') },
  ];

  /** Views opened so far: each loads once it is, and stays when another is picked. */
  private readonly opened = linkedSignal<View, ReadonlySet<View>>({
    source: this.view,
    computation: (view, before) => new Set([...(before?.value ?? []), view]),
  });

  /**
   * The ticker and day a view reads, once it was opened. Compared by content:
   * opening another view must not fetch this one again.
   */
  private asked(view: View) {
    return computed(
      () =>
        this.ticker() && this.opened().has(view)
          ? { ticker: this.ticker(), day: this.day() || undefined }
          : undefined,
      { equal: (a, b) => a?.ticker === b?.ticker && a?.day === b?.day },
    );
  }
  private readonly askedAccounts = this.asked('accounts');
  private readonly askedInsiders = this.asked('insiders');
  private readonly askedAnalysts = this.asked('analysts');
  private readonly askedHolders = this.asked('holders');
  private readonly accountsQuery = computed(() => {
    const asked = this.askedAccounts();
    return asked && { ...asked, statement: this.statement(), frequency: this.frequency() };
  });

  protected readonly accounts = resource({
    params: () => this.accountsQuery(),
    loader: ({ params: p }) =>
      this.api.companyStatements(p.ticker, {
        statement: p.statement,
        frequency: p.frequency,
        as_of: p.day,
      }),
  });
  protected readonly insiders = resource({
    params: () => this.askedInsiders(),
    loader: ({ params: p }) => this.api.companyInsiders(p.ticker, { as_of: p.day, limit: 100 }),
  });
  protected readonly analysts = resource({
    params: () => this.askedAnalysts(),
    loader: ({ params: p }) => this.api.companyAnalysts(p.ticker, { as_of: p.day }),
  });
  protected readonly holders = resource({
    params: () => this.askedHolders(),
    loader: ({ params: p }) => this.api.companyHolders(p.ticker, { as_of: p.day, limit: 100 }),
  });

  protected readonly current = computed(() => this[this.view()]);
  /** No company behind it, or a ticker Stonks has no profile of (said above). */
  protected readonly hidden = computed(() => {
    const now = this.current();
    if ((now.error() as { status?: number } | undefined)?.status === 404) return true;
    return now.hasValue() && now.value()?.missing === 'not_a_company';
  });
  protected readonly table = computed(() =>
    this.accounts.hasValue() ? statementTable(this.accounts.value()) : null,
  );
  protected readonly trades = computed(() =>
    this.insiders.hasValue() ? (this.insiders.value().trades ?? []) : [],
  );

  protected readonly insiderSummary = computed(() => {
    if (!this.insiders.hasValue()) return '';
    const r = this.insiders.value().recent!;
    const { purchases = 0, sales = 0, days = 90 } = r;
    if (!purchases && !sales) {
      return t('No market purchases or sales in the last {days} days.', { days });
    }
    const worth = (value: number | null | undefined) =>
      value == null
        ? t('value not known')
        : formatMoney(value, { currency: r.currency, digits: 0 });
    return t(
      'In the last {days} days, market purchases: {bought} ({boughtValue}). Market sales: {sold} ({soldValue}).',
      {
        days,
        bought: formatNumber(purchases),
        boughtValue: worth(r.purchased_value),
        sold: formatNumber(sales),
        soldValue: worth(r.sold_value),
      },
    );
  });

  protected readonly tradeColumns: TableColumn<InsiderTrade>[] = [
    {
      key: 'owner_name',
      label: msg('Who'),
      value: (r) => r.owner_name ?? t('Name not given'),
      mobile: 'title',
      wrap: true,
      hoist: 'never',
    },
    {
      key: 'kind',
      label: msg('What'),
      value: (r) => t(TRADE_WORDS[r.kind]),
      mobile: 'inline',
      hoist: 'never',
      priority: 1,
    },
    { key: 'transaction_date', label: msg('Traded'), format: 'date', hoist: 'never', priority: 1 },
    { key: 'shares', label: msg('Shares'), format: 'quantity' },
    { key: 'price', label: msg('Price'), format: 'price', currency: (r) => r.currency },
    {
      key: 'value',
      label: msg('Value'),
      format: 'money',
      currency: (r) => r.currency,
      digits: 0,
      mobile: 'figure',
    },
    {
      key: 'filing_date',
      label: msg('Reported on'),
      format: 'date',
      missing: msg('Not given'),
      hoist: 'never',
    },
    {
      key: 'role',
      label: msg('Role'),
      value: (r) =>
        r.owner_title || (r.owner_relation ? t(ROLE_WORDS[r.owner_relation] ?? 'Other') : null),
      priority: 3,
    },
    { key: 'shares_after', label: msg('Shares held after'), format: 'quantity', priority: 3 },
    { key: 'url', label: msg('Report'), sortable: false, priority: 3 },
  ];
  protected readonly ratingColumns: TableColumn<AnalystRatings>[] = [
    { key: 'seen_on', label: msg('Seen on'), format: 'date', mobile: 'title' },
    {
      key: 'target_price',
      label: msg('Average price target'),
      format: 'price',
      currency: () => (this.analysts.hasValue() ? this.analysts.value().currency : null),
      mobile: 'figure',
    },
    {
      key: 'buys',
      label: msg('Buy'),
      value: (r) => (r.strong_buy ?? 0) + (r.buy ?? 0),
      format: 'integer',
      help: false,
    },
    { key: 'hold', label: msg('Hold'), format: 'integer', help: false },
    {
      key: 'sells',
      label: msg('Sell'),
      value: (r) => (r.sell ?? 0) + (r.strong_sell ?? 0),
      format: 'integer',
      help: false,
    },
  ];
  protected readonly estimateColumns: TableColumn<AnalystEstimate>[] = [
    {
      key: 'period',
      label: msg('Period'),
      value: (r) => t(PERIOD_WORDS[r.period]),
      mobile: 'title',
      sortable: false,
    },
    { key: 'period_end', label: msg('Period ending'), format: 'date', mobile: 'inline' },
    {
      key: 'eps_avg',
      label: msg('Earnings per share'),
      format: 'number',
      digits: 2,
      mobile: 'figure',
    },
    {
      key: 'eps_range',
      label: msg('Lowest to highest'),
      value: (r) => range(r.eps_low, r.eps_high),
      align: 'end',
      sortable: false,
    },
    { key: 'eps_analysts', label: msg('Analysts'), format: 'integer', help: false },
    {
      key: 'revenue_avg',
      label: msg('Revenue'),
      format: 'number',
      display: (r) => formatNumber(r.revenue_avg, { compact: true }),
      help: false,
    },
    {
      key: 'seen_at',
      label: msg('Seen on'),
      format: 'date',
      missing: msg('Not recorded'),
    },
  ];
  protected readonly holderColumns: TableColumn<CompanyHolder>[] = [
    { key: 'name', label: msg('Holder'), mobile: 'title', wrap: true },
    {
      key: 'kind',
      label: msg('Kind'),
      value: (r) => (r.kind === 'fund' ? t('Fund') : t('Institution')),
      mobile: 'inline',
      facet: true,
    },
    {
      key: 'shares_pct',
      label: msg('Part of the company'),
      value: (r) => (r.shares_pct == null ? null : r.shares_pct / 100),
      format: 'percent',
      mobile: 'figure',
      priority: 1,
    },
    { key: 'shares', label: msg('Shares'), format: 'quantity' },
    {
      key: 'change_shares',
      label: msg('Change in shares'),
      format: 'number',
      display: (r) => formatNumber(r.change_shares, { digits: 0, signed: true }),
    },
    {
      key: 'report_date',
      label: msg('Held on'),
      format: 'date',
      hoist: 'never',
      priority: 1,
    },
  ];

  protected pickDay(input: HTMLInputElement): void {
    const value = input.value;
    if (value && value < this.firstDay) return;
    // a day to come has no figures: the field must not name it over today's
    if (value > this.today) input.value = '';
    this.day.set(value < this.today ? value : '');
  }

  protected date(value: string): string {
    return formatDate(value);
  }

  protected dates(values: string[]): string {
    return values.map((v) => formatDate(v)).join(', ');
  }
}

function range(low: number | null | undefined, high: number | null | undefined): string | null {
  if (low == null || high == null) return null;
  const two = { digits: 2, fixed: true };
  return t('{low} to {high}', { low: formatNumber(low, two), high: formatNumber(high, two) });
}
