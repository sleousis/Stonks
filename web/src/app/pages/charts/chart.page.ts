import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { ChartsService } from '../../api/charts.service';
import type { ChartFillView, ChartSignalView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { LivePricesService } from '../../core/live/live-prices.service';
import { LivePrice } from '../../shared/ui/live-price';
import { PriceChart } from '../../shared/chart/price-chart';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { PctPipe } from '../../shared/format.pipes';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { rowStrategyName } from '../../shared/strategy-names';
import { formatDate, formatPrice, splitMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { SideTag } from '../../shared/ui/side-tag';
import type { PillTone } from '../../shared/ui/status-pill';
import { NoBook } from '../../shared/ui/no-book';
import { EmptyState, ErrorState, LoadingState, PartialNote } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { WatchlistFilter } from '../../shared/ui/watchlist-filter';
import { AlertCallout } from './alert-callout';
import { ForecastFan } from './forecast-fan';
import { InstrumentFacts } from './instrument-facts';
import { HelpTip } from '../../shared/ui/help-tip';
import { ValueText } from '../../shared/ui/value-text';
import {
  AVERAGES,
  type ChartOptions,
  RANGES,
  type RangeId,
  WARMUP,
  chartData,
  chartSummary,
} from './chart-data';
import {
  MAX_COMPARED,
  SHARPE_WINDOWS,
  type SharpeWindow,
  addTickers,
  compareRows,
  compareSeries,
  compareSummary,
  parseTickers,
  performanceSeries,
  performanceSummary,
} from './compare-data';

const SIGNAL_WORDS: Record<string, { word: string; tone: PillTone }> = {
  entry: { word: msg('Entry'), tone: 'positive' },
  exit: { word: msg('Exit'), tone: 'neutral' },
  increase: { word: msg('Add'), tone: 'positive' },
  decrease: { word: msg('Trim'), tone: 'neutral' },
  risk: { word: msg('Risk'), tone: 'warn' },
};

/**
 * A price chart per ticker: daily candles and volume, moving averages, your
 * fills marked B and S, and the strategies' signals as dots, with the same
 * fills and signals listed below for screen readers and phones. Below the
 * candles: other tickers compared on one scale (rebased to 100, kept in
 * `?vs=`), and the ticker's rolling Sharpe with its drawdown.
 */
@Component({
  selector: 'app-chart-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    AlertCallout,
    GuardedSection,
    RouterLink,
    PageHeader,
    LivePrice,
    PriceChart,
    TimeSeriesChart,
    DataTable,
    SideTag,
    WatchlistFilter,
    LoadingState,
    PartialNote,
    EmptyState,
    ErrorState,
    NoBook,
    PctPipe,
    TickerInput,
    HelpTip,
    ValueText,
    InstrumentFacts,
    ForecastFan,
    TranslatePipe,
  ],
  templateUrl: './chart.page.html',
  styleUrl: './chart.page.scss',
})
export class ChartPage {
  /** Route param (`/charts/:ticker`); absent on `/charts`. */
  readonly ticker = input<string>();
  /** Query param `?vs=MSFT.US,SPY.US`: tickers compared with this one. */
  readonly vs = input<string>();
  /** Query param `?alert=price.12`: the alert whose notification opened this page. */
  readonly alert = input<string>();

  private readonly api = inject(ChartsService);
  private readonly router = inject(Router);
  private readonly portfolioCtx = inject(PortfolioContextService);
  protected readonly watch = inject(WatchlistContextService);
  protected readonly session = inject(SessionService);
  /** No portfolio at all: the fills panel offers to open one (UX-13). */
  protected readonly noBook = this.portfolioCtx.noBook;

  protected readonly ranges = RANGES;
  protected readonly averages = AVERAGES;

  protected readonly symbol = computed(() => (this.ticker() ?? '').trim().toUpperCase());
  protected readonly range = signal<RangeId>('1y');
  protected readonly shownAverages = signal<readonly number[]>([50, 200]);
  protected readonly showFills = signal(true);
  protected readonly showSignals = signal(true);
  protected readonly showVolume = signal(true);

  private readonly bars = computed(() => RANGES.find((r) => r.id === this.range())?.bars ?? 252);

  // ---- compare and performance ---------------------------------------------------
  protected readonly maxCompared = MAX_COMPARED;
  protected readonly sharpeWindows = SHARPE_WINDOWS;
  protected readonly sharpeWindow = signal<SharpeWindow>(63);
  /** Tickers on the compare chart next to this one. */
  protected readonly compared = linkedSignal(() =>
    parseTickers(this.vs())
      .filter((t) => t !== this.symbol())
      .slice(0, MAX_COMPARED),
  );

  /**
   * Compare and the rolling Sharpe sit below the candles, off the first
   * screen on phones and tablets: their request and charts wait until the
   * panel nears the viewport or someone uses it, so the first paint costs
   * one chart.
   */
  private readonly analysis = viewChild<ElementRef<HTMLElement>>('analysis');
  private readonly analysisNear = signal(false);

  protected readonly comparison = resource({
    params: () =>
      this.symbol() && this.analysisNear()
        ? {
            tickers: [this.symbol(), ...this.compared()],
            limit: Math.min(5_000, this.bars()),
            window: this.sharpeWindow(),
          }
        : undefined,
    loader: ({ params }) =>
      this.api.compare(params.tickers, { limit: params.limit, window: params.window }),
  });
  protected readonly compareLines = computed(() =>
    this.comparison.hasValue() ? compareSeries(this.comparison.value()) : [],
  );
  protected readonly compareCaption = computed(() =>
    this.comparison.hasValue() ? compareSummary(this.comparison.value()) : null,
  );
  protected readonly compareTable = computed(() =>
    this.comparison.hasValue() ? compareRows(this.comparison.value()) : [],
  );
  /** The chart's own ticker in the comparison (absent without prices). */
  private readonly own = computed(() =>
    this.comparison.hasValue()
      ? (this.comparison.value().series.find((s) => s.ticker === this.symbol()) ?? null)
      : null,
  );
  protected readonly performance = computed(() => {
    const own = this.own();
    return own ? performanceSeries(own, this.comparison.value()!.window) : [];
  });
  protected readonly performanceText = computed(() => {
    const own = this.own();
    return own ? performanceSummary(own, this.comparison.value()!.window) : null;
  });

  protected readonly chart = resource({
    params: () =>
      this.symbol()
        ? {
            ticker: this.symbol(),
            limit: Math.min(5_000, this.bars() + WARMUP),
            portfolio: this.portfolioCtx.selectedId(),
          }
        : undefined,
    loader: ({ params }) => this.api.chart(params.ticker, { limit: params.limit }),
  });

  protected readonly options = computed<ChartOptions>(() => ({
    bars: this.bars(),
    averages: this.shownAverages(),
    fills: this.showFills(),
    signals: this.showSignals(),
    volume: this.showVolume(),
  }));
  protected readonly data = computed(() =>
    this.chart.hasValue() ? chartData(this.chart.value(), this.options()) : null,
  );
  protected readonly summary = computed(() => {
    const d = this.data();
    return d ? chartSummary(this.symbol(), d) : null;
  });
  private readonly latest = inject(LivePricesService).of(this.symbol);
  /** The latest price, the day's change and the change over the range. */
  protected readonly quote = computed(() => {
    const candles = this.data()?.candles ?? [];
    const last = candles.at(-1);
    if (!last) return null;
    const prev = candles.at(-2);
    const first = candles[0];
    const now = this.latest();
    // A price newer than the last close leads, with its change since then.
    const fresh = now !== null && now.state !== 'close' && now.change !== null;
    const price = fresh ? now.price : last.close;
    const [whole, cents] = splitMoney(formatPrice(price, this.data()?.currency));
    return {
      whole,
      cents,
      fresh,
      day: fresh ? now.change : prev && prev.close > 0 ? last.close / prev.close - 1 : null,
      range: first.close > 0 ? last.close / first.close - 1 : null,
    };
  });
  protected readonly rangeLabel = computed(
    () => RANGES.find((r) => r.id === this.range())?.label ?? '',
  );

  /** "Up 12.40% over 1Y, with 3 of your fills and 2 strategy signals marked." */
  /**
   * The range and the last close date, never the move again: the figure
   * right under the title already says it (F120).
   */
  protected readonly standfirst = computed(() => {
    const q = this.quote();
    const d = this.data();
    if (!this.symbol() || !q || !d || q.range === null) {
      return t('Daily candles with volume, moving averages, your fills and strategy signals.');
    }
    const last = d.candles.at(-1)?.time;
    const range = t(this.rangeLabel());
    const span =
      typeof last === 'string'
        ? t('Daily candles over {range}, last close {date}', { range, date: formatDate(last) })
        : t('Daily candles over {range}', { range });
    const fills = d.markers.filter((m) => m.kind === 'buy' || m.kind === 'sell').length;
    const signals = d.markers.length - fills;
    const marks: string[] = [];
    if (fills) {
      marks.push(fills === 1 ? t('1 of your fills') : t('{n} of your fills', { n: fills }));
    }
    if (signals) {
      marks.push(
        signals === 1 ? t('1 strategy signal') : t('{n} strategy signals', { n: signals }),
      );
    }
    return marks.length
      ? t('{span}, with {marks} marked.', { span, marks: marks.join(` ${t('and')} `) })
      : `${span}.`;
  });

  /** Phones: the drawing toggles fold behind Layers (F66). */
  protected readonly layersOpen = signal(false);
  /** How many layers are drawn, for the folded Layers button. */
  protected readonly layersOn = computed(
    () =>
      this.shownAverages().length +
      Number(this.showFills()) +
      Number(this.showSignals()) +
      Number(this.showVolume()),
  );

  protected readonly fills = computed<ChartFillView[]>(() =>
    this.chart.hasValue() ? [...this.chart.value().fills].reverse() : [],
  );
  protected readonly signals = computed<ChartSignalView[]>(() =>
    this.chart.hasValue() ? [...this.chart.value().signals].reverse() : [],
  );

  /** Tickers of the picked watchlist, to jump between charts. */
  protected readonly listTickers = computed(() => this.watch.selected()?.tickers ?? []);
  /** For the empty page: the tickers on your watchlists, at most twelve, as links. */
  protected readonly quickTickers = computed(() =>
    [...new Set(this.watch.lists().flatMap((l) => l.tickers))].slice(0, 12),
  );

  protected readonly fillColumns: TableColumn<ChartFillView>[] = [
    { key: 'filled_at', label: msg('Date'), format: 'date', mobile: 'title' },
    { key: 'side', label: msg('Side'), format: 'side', hoist: 'never' },
    { key: 'quantity', label: msg('Qty'), value: (f) => Math.abs(f.quantity), format: 'quantity' },
    { key: 'price', label: msg('Price'), format: 'price', currency: (f) => f.currency },
    {
      key: 'strategy_id',
      label: msg('Strategy'),
      value: (f) => rowStrategyName(f) ?? '',
      mobile: 'hide',
    },
  ];
  protected readonly signalColumns: TableColumn<ChartSignalView>[] = [
    { key: 'as_of', label: msg('Date'), format: 'date', mobile: 'title' },
    {
      key: 'kind',
      label: msg('Signal'),
      format: 'status',
      facet: true,
      hoist: 'never',
      status: (s) => SIGNAL_WORDS[s.kind] ?? null,
      mobile: 'inline',
    },
    {
      key: 'strategy_id',
      label: msg('Strategy'),
      value: (s) => rowStrategyName(s) ?? '',
      wrap: true,
    },
    {
      key: 'target_weight',
      label: msg('Target weight'),
      value: (s) => s.target_weight ?? null,
      format: 'percent',
      mobile: 'figure',
      help: 'Target weight',
    },
    {
      key: 'reason',
      label: msg('Why'),
      value: (s) => s.reason ?? '',
      priority: 3,
      group: msg('Why'),
    },
  ];
  protected readonly fillKey = (f: ChartFillView) => `${f.order_client_id}-${f.filled_at}`;
  protected readonly signalKey = (s: ChartSignalView) => `${s.as_of}-${s.strategy_id}-${s.kind}`;

  constructor() {
    effect((onCleanup) => {
      const el = this.analysis()?.nativeElement;
      if (!el || untracked(this.analysisNear)) return;
      if (typeof IntersectionObserver !== 'function') {
        this.analysisNear.set(true);
        return;
      }
      const seen = new IntersectionObserver(
        (entries) => {
          if (!entries.some((e) => e.isIntersecting)) return;
          this.analysisNear.set(true);
          seen.disconnect();
        },
        { rootMargin: '200px 0px' },
      );
      seen.observe(el);
      onCleanup(() => seen.disconnect());
    });
    void this.portfolioCtx.load();
  }

  /** A pick in the finder opens that ticker's chart; removing it goes back to the picker. */
  protected open(tickers: string[]): void {
    const [t] = tickers;
    void this.router.navigate(t ? ['/charts', t] : ['/charts']);
  }

  /** The compare field's value: never the chart's own ticker, at most the cap. */
  protected compareWith(tickers: string[]): void {
    this.setCompared(addTickers(this.symbol(), [], tickers));
  }

  /** Keep the compared tickers in the address, so a link reopens the same chart. */
  private setCompared(list: string[]): void {
    this.compared.set(list);
    this.analysisNear.set(true);
    void this.router.navigate([], {
      queryParams: { vs: list.length ? list.join(',') : null },
      queryParamsHandling: 'merge',
      replaceUrl: true,
      // Stay at the panel: by default every navigation goes to the top.
      scroll: 'manual',
    });
  }

  protected toggleAverage(length: number): void {
    this.shownAverages.update((list) =>
      list.includes(length) ? list.filter((l) => l !== length) : [...list, length],
    );
  }
}
