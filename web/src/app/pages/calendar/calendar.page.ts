import {
  ChangeDetectionStrategy,
  Component,
  type OnInit,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { TickerName } from '../../shared/ticker/ticker-name';
import type {
  CalendarView,
  DividendEvent,
  EarningsEvent,
  EconomicEvent,
  FilingEvent,
} from '../../api/models';

import { CalendarsService, type NewsQuery } from '../../api/calendars.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, isoDay, zoneName } from '../../core/format/format';
import { enumCodec, readStored, writeStored } from '../../core/storage/stored';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { DataCoverageService, DataPlanNote } from '../../shared/ui/data-plan-note';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PageHeader } from '../../shared/ui/page-header';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState, PartialNote } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import {
  type AgendaDay,
  type AgendaItem,
  type CalendarScope,
  KIND_LABELS,
  addDays,
  agendaDayLabel,
  calendarFreshness,
  dividendItem,
  earningsItem,
  economicItem,
  economicRelease,
  economicValue,
  filingItem,
  filingItemsLabel,
  groupByDay,
  importanceLabel,
  parseCountries,
  parseTickers,
  relativeDay,
  reportWhen,
  safeUrl,
  scopeQuery,
  timingLabel,
  windowError,
  withHolders,
} from './calendar-view';
import { CalendarSubscribe } from './calendar-subscribe';
import { NewsPanel } from './news-panel';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

type Tab = 'all' | 'earnings' | 'dividends' | 'economic' | 'filings' | 'news';

/** How one kind of event shows: the day agenda, or the sortable table. */
export type CalendarLayout = 'agenda' | 'table';

export const CALENDAR_VIEW_KEY = 'stonks.calendar.view';

const VIEWS: SegmentOption<CalendarLayout>[] = [
  { value: 'agenda', label: msg('Agenda') },
  { value: 'table', label: msg('Table') },
];

const VIEW_CODEC = enumCodec<CalendarLayout>(['agenda', 'table']);

function storedView(): CalendarLayout {
  return readStored(CALENDAR_VIEW_KEY, VIEW_CODEC, 'agenda');
}

/** An economic figure column, in the release's own unit (old calendar.page.ts:58). */
function economicFigure(
  key: 'actual' | 'estimate' | 'previous',
  label: string,
): TableColumn<EconomicEvent> {
  return { key, label, format: 'number', help: false, display: (e) => economicValue(e[key], e) };
}

const CALENDAR_NAMES: Record<NonNullable<CalendarView['not_refreshed']>[number], string> = {
  earnings: msg('Earnings reports'),
  dividends: msg('Ex-dividend dates'),
  economic: msg('Economic releases'),
};

/** Rows shown before "Show more". */
const ROW_STEP = 120;

const SCOPES: SegmentOption<CalendarScope>[] = [
  { value: 'holdings', label: msg('Your holdings') },
  { value: 'watchlists', label: msg('My lists') },
  { value: 'tickers', label: msg('Tickers') },
  { value: 'all', label: msg('Everything') },
];

/** Days shown by default: the next 30, or the last 30 for filings. */
const DEFAULT_DAYS = 30;

/** A From and To pair. */
interface DayRange {
  start: string;
  end: string;
}

/**
 * Earnings, ex-dividend dates and economic releases for your holdings, a
 * watchlist, some tickers or the whole market, the SEC filings (8-K) of
 * those companies with a link to each document, and the news on them.
 *
 * `?ticker=&date=` (the event alerts link here) show one ticker from that day.
 * `?country=&date=` (the economic release alerts) show that country's releases.
 */
@Component({
  selector: 'app-calendar-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TickerName,
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    Segmented,
    LoadingState,
    ErrorState,
    EmptyState,
    NewsPanel,
    CalendarSubscribe,
    DataPlanNote,
    DataTable,
    TableCell,
    TickerInput,
    ModeStamp,
    PartialNote,
  ],
  templateUrl: './calendar.page.html',
  styleUrl: './calendar.page.scss',
})
export class CalendarPage implements OnInit {
  private readonly api = inject(CalendarsService);
  protected readonly watchlists = inject(WatchlistContextService);

  /** Deep link from an event alert: one ticker, from that day. */
  readonly ticker = input<string>();
  readonly date = input<string>();
  /** Deep link from an economic release alert: that country's releases. */
  readonly country = input<string>();

  protected readonly scopes = SCOPES;
  protected readonly scope = signal<CalendarScope>('holdings');
  /** Below 1100px the filters start folded (F78); from 1100px they always show. */
  protected readonly filtersOpen = signal(false);
  /** What the folded filters are set to, on their one row: "Your holdings, 5 Dec to 4 Jan". */
  protected readonly filterSummary = computed(() => {
    const who = t(SCOPES.find((s) => s.value === this.scope())?.label ?? '');
    return t('{who}, {start} to {end}', {
      who,
      start: formatDate(this.start()),
      end: formatDate(this.end()),
    });
  });
  protected readonly watchlistId = signal<string | null>(null);
  /** The ticker field's value; `tickers` is what was last shown. */
  protected readonly tickerDraft = signal<string[]>([]);
  private readonly tickers = signal<readonly string[]>([]);
  /** The window of earnings, dividends and releases: the next 30 days. */
  private readonly ahead = signal<DayRange>({
    start: isoDay(),
    end: addDays(isoDay(), DEFAULT_DAYS),
  });
  /** The window of filings, which are past events: the last 30 days. */
  private readonly past = signal<DayRange>({
    start: addDays(isoDay(), -DEFAULT_DAYS),
    end: isoDay(),
  });
  /** From and To show the window of the open tab. */
  private readonly range = computed(() => (this.tab() === 'filings' ? this.past() : this.ahead()));
  protected readonly start = computed(() => this.range().start);
  protected readonly end = computed(() => this.range().end);
  protected readonly countriesText = signal('');
  private readonly countries = signal<readonly string[]>([]);
  protected readonly tab = signal<Tab>('all');
  /** How many agenda rows show; "Show more" adds a step. */
  protected readonly limit = signal(ROW_STEP);

  protected readonly rangeError = computed(() => windowError(this.start(), this.end()));

  /** The scope as the API takes it, or null when it cannot be asked yet. */
  protected readonly query = computed(() =>
    scopeQuery({
      scope: this.scope(),
      watchlistId: this.watchlistId(),
      tickers: this.tickers(),
    }),
  );

  protected readonly calendar = resource({
    params: () => {
      const q = this.query();
      const { start, end } = this.ahead();
      if (!q || windowError(start, end)) return undefined;
      const countries = this.countries();
      return {
        ...q,
        start,
        end,
        ...(countries.length ? { countries: countries.join(',') } : {}),
      };
    },
    loader: ({ params }) => this.api.calendar(params),
  });

  /** Filings over the past window, read once the Filings tab opens. */
  protected readonly filingsCalendar = resource({
    params: () => {
      const q = this.query();
      const { start, end } = this.past();
      if (this.tab() !== 'filings' || !q || windowError(start, end)) return undefined;
      return { ...q, start, end };
    },
    loader: ({ params }) => this.api.calendar(params),
  });

  /** The read behind the open tab. */
  protected readonly shown = computed(() =>
    this.tab() === 'filings' ? this.filingsCalendar : this.calendar,
  );

  /** News has no "everything" scope. */
  protected readonly newsQuery = computed<NewsQuery | null>(() => {
    const q = this.query();
    return q && q.scope !== 'all' ? q : null;
  });

  protected readonly tabOptions = computed<SegmentOption<Tab>[]>(() => {
    const v = this.calendar.hasValue() ? this.calendar.value() : null;
    const count = (n: number | undefined) => (n === undefined ? '' : ` (${n})`);
    return [
      {
        value: 'all',
        label: `${t('All')}${count(v ? v.earnings.length + v.dividends.length + v.economic.length : undefined)}`,
      },
      { value: 'earnings', label: `${t('Earnings')}${count(v?.earnings.length)}` },
      { value: 'dividends', label: `${t('Ex-dividend')}${count(v?.dividends.length)}` },
      { value: 'economic', label: `${t('Economic')}${count(v?.economic.length)}` },
      {
        value: 'filings',
        label: `${t('Filings')}${count(this.filingsCalendar.hasValue() ? this.filingsCalendar.value().filings?.length : undefined)}`,
      },
      { value: 'news', label: t('News') },
    ];
  });

  protected readonly tabTitle = computed(() => {
    switch (this.tab()) {
      case 'dividends':
        return t('Ex-dividend dates');
      case 'economic':
        return t('Economic releases');
      case 'filings':
        return t('SEC filings');
      case 'earnings':
        return t('Earnings reports');
      default:
        return t('Coming up');
    }
  });

  /** The events of the open tab, grouped by day. */
  protected readonly agenda = computed<AgendaDay[]>(() => {
    const read = this.shown();
    if (!read.hasValue()) return [];
    const v = read.value();
    const tab = this.tab();
    const items: AgendaItem[] = [];
    if (tab === 'all' || tab === 'earnings') items.push(...v.earnings.map(earningsItem));
    if (tab === 'all' || tab === 'dividends') items.push(...v.dividends.map(dividendItem));
    if (tab === 'all' || tab === 'economic') items.push(...v.economic.map(economicItem));
    if (tab === 'filings') items.push(...(v.filings ?? []).map(filingItem));
    return groupByDay(withHolders(items, v.held_in), tab === 'filings');
  });

  protected readonly eventCount = computed(() =>
    this.agenda().reduce((n, d) => n + d.items.length, 0),
  );

  /** The days shown, cut after `limit` rows. */
  protected readonly shownDays = computed<AgendaDay[]>(() => {
    let left = this.limit();
    const out: AgendaDay[] = [];
    for (const d of this.agenda()) {
      if (left <= 0) break;
      out.push(d.items.length <= left ? d : { day: d.day, items: d.items.slice(0, left) });
      left -= d.items.length;
    }
    return out;
  });

  /** "3 earnings reports, 1 ex-dividend date and 4 releases from 2026-10-12 to 2026-11-11." */
  protected readonly standfirst = computed(() => {
    const base = t(
      'Earnings, ex-dividend dates, economic releases and SEC filings for what you hold or watch.',
    );
    if (!this.calendar.hasValue()) return base;
    const v = this.calendar.value();
    const plural = (n: number, one: string, many: string) => t(n === 1 ? one : many, { n });
    const parts = [
      plural(v.earnings.length, msg('{n} earnings report'), msg('{n} earnings reports')),
      plural(v.dividends.length, msg('{n} ex-dividend date'), msg('{n} ex-dividend dates')),
      plural(v.economic.length, msg('{n} economic release'), msg('{n} economic releases')),
    ];
    const { start, end } = this.ahead();
    const dates = { start: formatDate(start), end: formatDate(end) };
    if (v.earnings.length + v.dividends.length + v.economic.length === 0) {
      return t('No earnings, ex-dividend dates or economic releases from {start} to {end}.', dates);
    }
    return t('{earnings}, {dividends} and {economic} from {start} to {end}.', {
      earnings: parts[0],
      dividends: parts[1],
      economic: parts[2],
      ...dates,
    });
  });

  /**
   * Each single kind of event can also show as the sortable table it was
   * before the agenda (old calendar.page.ts:248), 50 rows a page. The choice
   * is remembered on this device.
   */
  protected readonly views = VIEWS;
  protected readonly view = signal<CalendarLayout>(storedView());
  protected readonly tableView = computed(
    () => this.view() === 'table' && this.tab() !== 'all' && this.tab() !== 'news',
  );
  protected pickView(view: CalendarLayout): void {
    this.view.set(view);
    // Storage is off: the choice lasts for this visit only.
    writeStored(CALENDAR_VIEW_KEY, view, VIEW_CODEC);
  }

  protected readonly earningsColumns: TableColumn<EarningsEvent>[] = [
    { key: 'report_date', label: msg('Date'), format: 'date' },
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'name', label: msg('Company'), mobile: 'hide', wrap: true },
    {
      key: 'when',
      label: msg('When'),
      value: (e) => timingLabel(e.before_after_market),
      display: (e) => reportWhen(e),
      facet: true,
    },
    {
      key: 'period_end',
      label: msg('Quarter ending'),
      format: 'date',
      priority: 3,
      group: msg('Report'),
    },
    {
      key: 'eps_estimate',
      label: msg('EPS estimate'),
      format: 'money',
      currency: (e) => e.currency,
    },
    { key: 'eps_actual', label: msg('EPS actual'), format: 'money', currency: (e) => e.currency },
    {
      key: 'surprise',
      label: msg('Surprise'),
      format: 'signedPercent',
      tone: true,
      value: (e) => (typeof e.surprise_percent === 'number' ? e.surprise_percent / 100 : null),
      mobile: 'hide',
    },
  ];
  protected readonly dividendColumns: TableColumn<DividendEvent>[] = [
    { key: 'ex_date', label: msg('Ex-dividend'), format: 'date' },
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'name', label: msg('Company'), mobile: 'hide', wrap: true },
    { key: 'amount', label: msg('Amount'), format: 'money', currency: (d) => d.currency },
    { key: 'record_date', label: msg('Record'), format: 'date', priority: 3, group: msg('Dates') },
    { key: 'pay_date', label: msg('Paid'), format: 'date' },
  ];
  protected readonly economicColumns: TableColumn<EconomicEvent>[] = [
    { key: 'event_time', label: msg('Time'), format: 'datetime' },
    { key: 'event_type', label: msg('Release'), mobile: 'title', value: (e) => economicRelease(e) },
    { key: 'country', label: msg('Country'), facet: true },
    {
      key: 'importance',
      label: msg('Importance'),
      value: (e) => importanceLabel(e.importance),
      facet: true,
    },
    { key: 'period', label: msg('Period'), priority: 3, group: msg('Release') },
    economicFigure('actual', msg('Actual')),
    economicFigure('estimate', msg('Estimate')),
    { ...economicFigure('previous', msg('Previous')), mobile: 'hide' },
  ];
  protected readonly filingColumns: TableColumn<FilingEvent>[] = [
    { key: 'accepted_at', label: msg('Filed'), format: 'datetime' },
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'name', label: msg('Company'), mobile: 'hide', wrap: true },
    // The form opens the document on SEC: no column of the same link text.
    { key: 'form', label: msg('Form'), facet: true },
    {
      key: 'items',
      label: msg('What it announces'),
      value: (f) => filingItemsLabel(f),
      wrap: true,
    },
  ];
  protected readonly safeUrl = safeUrl;
  protected readonly filingKey = (f: FilingEvent) => `${f.ticker}|${f.accepted_at}|${f.form}`;
  protected readonly earningsKey = (e: EarningsEvent) => `${e.ticker}|${e.period_end}`;
  protected readonly dividendKey = (d: DividendEvent) => `${d.ticker}|${d.ex_date}`;
  protected readonly economicKey = (e: EconomicEvent) =>
    `${e.country}|${e.event_time}|${e.event_type}|${e.comparison}`;

  protected readonly kindLabels = KIND_LABELS;
  protected readonly dayLabel = agendaDayLabel;
  protected readonly relative = (day: string) => relativeDay(day);

  protected showMore(): void {
    this.limit.update((n) => n + ROW_STEP);
  }

  protected pickTab(tab: Tab): void {
    this.tab.set(tab);
    this.limit.set(ROW_STEP);
  }

  /**
   * Your holdings with nothing held: a first-time person sees why the
   * agenda has no company events and where to go instead (REQ-UNIV-CAL-20).
   */
  protected readonly holdsNothing = computed(() => {
    const read = this.calendar;
    return (
      this.scope() === 'holdings' && read.hasValue() && (read.value().tickers ?? []).length === 0
    );
  });

  /** The note shows on the tabs that follow holdings. Economic releases do
   * not depend on them, so an empty Economic tab says there are none. */
  protected readonly firstUse = computed(
    () => this.holdsNothing() && ['all', 'earnings', 'dividends'].includes(this.tab()),
  );

  /** When the calendars last updated, and whether that is too long ago (REQ-UNIV-CAL-21). */
  protected readonly freshness = computed(() => {
    const read = this.shown();
    if (!read.hasValue()) return null;
    const v = read.value();
    return calendarFreshness(v.refreshed_at, v.stale);
  });

  /** What the dates of the open tab mean (REQ-UNIV-XC-12). */
  protected readonly dateMeaning = computed(() => {
    const zone = zoneName();
    switch (this.tab()) {
      case 'earnings':
      case 'dividends':
        return t("Days are the exchange's own dates.");
      case 'economic':
      case 'filings':
        return t('Times are in {zone}.', { zone });
      default:
        return t("Report and ex-dividend days are the exchange's own dates, times are in {zone}.", {
          zone,
        });
    }
  });

  /** The calendars the last update could not read, by the name of their tab. */
  protected readonly notRefreshed = computed(() => {
    const read = this.shown();
    const failed = read.hasValue() ? (read.value().not_refreshed ?? []) : [];
    return failed.map((kind) => t(CALENDAR_NAMES[kind]));
  });

  /** "Pick tickers": the tickers scope with the filters open on a phone. */
  protected pickTickers(): void {
    this.scope.set('tickers');
    this.filtersOpen.set(true);
  }

  protected readonly emptyMessage = computed(() => {
    switch (this.scope()) {
      case 'holdings':
        return t('Nothing you hold has one coming. Try more days, or a watchlist.');
      case 'watchlists':
        return t('Nothing you watch has one coming. Try more days.');
      case 'tickers':
        return t('These tickers have none in these days. Try more days.');
      default:
        return t('The calendars fill each morning. Try more days.');
    }
  });

  /** Filings are past events, and follow named companies only. */
  protected readonly filingsEmptyMessage = computed(() =>
    this.scope() === 'all'
      ? t('Filings show for your holdings, a watchlist or the tickers you name.')
      : t('Filings are past events: pick an earlier From date to see what these companies filed.'),
  );

  /** Whether calendars are stored: known before the events show. */
  protected readonly coverage = inject(DataCoverageService);

  constructor() {
    // Watchlists are personal: nothing to read for someone not signed in.
    // Read them fresh, so a list made since the app opened is offered.
    if (inject(SessionService).signedIn()) void this.watchlists.load(true);
  }

  ngOnInit(): void {
    const t = this.ticker();
    if (t) {
      const tickers = parseTickers(t);
      this.scope.set('tickers');
      this.tickerDraft.set(tickers);
      this.tickers.set(tickers);
    }
    const countries = parseCountries(this.country() ?? '');
    if (countries.length) {
      this.tab.set('economic');
      this.countriesText.set(countries.join(', '));
      this.countries.set(countries);
    }
    const d = this.date();
    if (d && /^\d{4}-\d{2}-\d{2}$/.test(d)) {
      this.ahead.set({ start: d, end: addDays(d, DEFAULT_DAYS) });
    }
  }

  /** A typed From or To, for the window of the open tab. */
  protected setRange(change: Partial<DayRange>): void {
    const window = this.tab() === 'filings' ? this.past : this.ahead;
    window.update((r) => ({ ...r, ...change }));
  }

  protected apply(): void {
    this.tickers.set([...this.tickerDraft()]);
  }

  /** A pick, a paste or a whole list shows its events at once. */
  protected setTickers(tickers: string[]): void {
    this.tickerDraft.set(tickers);
    this.apply();
  }

  protected applyCountries(): void {
    this.countries.set(parseCountries(this.countriesText()));
  }
}
