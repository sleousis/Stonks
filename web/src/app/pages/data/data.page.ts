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
import { RouterLink } from '@angular/router';

import type { DataHoldsView, IngestRunView } from '../../api/models';
import { MarketService } from '../../api/market.service';
import { SystemService } from '../../api/system.service';
import { SessionService } from '../../core/auth/session.service';
import { formatAgo } from '../../core/format/format';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keepLoaded } from '../../shared/ui/data-table/keep-latest';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { StatTile } from '../../shared/ui/stat-tile';
import { commonIntervals, kindLabel, runStatusLabel, updateOutcome } from './data-labels';
import { type CoveragePick, CoveragePanel } from './coverage-panel';
import { DataHoldsPanel } from './data-holds-panel';
import { EmptyDataHints } from './empty-data';
import { IngestPanel } from './ingest-panel';
import { IngestRunsPanel } from './ingest-runs-panel';
import { HistoryPanel } from './history-panel';
import { OptionStoragePanel } from './option-storage-panel';
import { RawTradesPanel } from './raw-trades-panel';
import { DataJobsPanel } from './data-jobs-panel';
import { DataTabs } from './data-tabs';
import { priceFreshnessLine } from './freshness';
import { InstrumentSearch } from './instrument-search';
import { PricePanel } from './price-panel';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';

const FALLBACK_INTERVALS = [{ code: '1d', is_intraday: false, seconds: 86_400 }];

/**
 * The price data we hold and how fresh it is, plus data updates. The page owns the
 * selected ticker and interval; each panel owns its own resource so one
 * failing route never blanks the rest. It leads with how fresh the daily
 * prices are (F63) and refreshes itself every minute (F119).
 */
@Component({
  selector: 'app-data-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    FirstView,
    GuardedSection,
    TranslatePipe,
    PageHeader,
    RouterLink,
    UpdatedAgo,
    StatTile,
    InstrumentSearch,
    CoveragePanel,
    DataHoldsPanel,
    PricePanel,
    IngestPanel,
    IngestRunsPanel,
    HistoryPanel,
    OptionStoragePanel,
    RawTradesPanel,
    DataJobsPanel,
    DataTabs,
  ],
  templateUrl: './data.page.html',
  styleUrl: './data.page.scss',
})
export class DataPage {
  private readonly system = inject(SystemService);
  private readonly market = inject(MarketService);
  protected readonly session = inject(SessionService);
  private readonly host = inject(ElementRef<HTMLElement>);

  private readonly hints = inject(EmptyDataHints);

  /** Query param `?instrument=` (e.g. from the command palette) preselects a ticker. */
  readonly instrument = input<string | undefined>();
  protected readonly ticker = linkedSignal<string | null>(() => this.instrument() ?? null);
  protected readonly interval = signal('1d');
  /** Bumped after a data update or on Refresh; panels refetch when it changes. */
  protected readonly refreshKey = signal(0);

  private readonly search = viewChild(InstrumentSearch);

  /** How many tickers are fresh: one small answer, never the whole list (REQ-DATA-PERF-1). */
  protected readonly daily = resource({ loader: () => this.market.priceFreshness() });
  private readonly lead = keepLoaded(this.daily);
  protected readonly freshness = computed(() => {
    const counts = this.lead();
    return counts ? priceFreshnessLine(counts) : null;
  });
  /** A fresh install: no daily price is stored. */
  protected readonly empty = computed(() => this.lead()?.stored === 0);
  /** What our data holds back, and the tickers the reader's portfolios hold. */
  protected readonly holds = signal<DataHoldsView | null>(null);
  protected readonly liveTickers = computed(
    () => new Set((this.holds()?.held_tickers ?? []).filter((h) => h.live).map((h) => h.ticker)),
  );
  /** Reloads the lead every minute; each reload refreshes the panels too. */
  protected readonly auto = autoRefresh(() => [this.daily]);

  protected readonly intervalInfo = resource({ loader: () => this.system.intervals() });
  protected readonly intervals = computed(() =>
    this.intervalInfo.hasValue() && this.intervalInfo.value().length
      ? this.intervalInfo.value()
      : FALLBACK_INTERVALS,
  );
  protected readonly intervalCodes = computed(() => this.intervals().map((i) => i.code));
  /** The price chart offers the common intervals only, plus the one picked from coverage. */
  protected readonly priceIntervals = computed(() =>
    commonIntervals(this.intervalCodes(), this.interval()),
  );

  /** The newest data updates, as the updates table last read them unfiltered. */
  protected readonly recent = signal<IngestRunView[] | null>(null);
  protected readonly last = computed(() => this.recent()?.[0] ?? null);
  /**
   * The freshness line and the last update are read (or could not be). The
   * panels below load after it. A read that hangs holds them back for three
   * seconds at most, see the template.
   */
  protected readonly firstViewIn = computed(
    () => this.recent() !== null && !['idle', 'loading'].includes(this.daily.status()),
  );
  /** Recent updates where some tickers failed: their bad bars are set aside. */
  protected readonly troubled = computed(
    () =>
      (this.recent() ?? []).filter((r) => (r.tickers_failed ?? 0) > 0 || r.status === 'error')
        .length,
  );

  protected readonly intro = t(
    'The price data we hold, how fresh it is, and the updates that fill it.',
  );
  /**
   * Price freshness first (F63): "All 5 tickers have fresh daily prices, to
   * 2026-12-04 at least." A running update follows it; the last update's
   * details are in the strip below.
   */
  protected readonly standfirst = computed(() => {
    const fresh = this.freshness();
    const last = this.last();
    const running =
      last?.status === 'running'
        ? ` ${t('An update of {what} is running now.', { what: kindLabel(last.kind).toLowerCase() })}`
        : '';
    if (fresh) return fresh + running;
    if (this.empty()) {
      return `${t('No daily prices stored yet.')} ${t(this.hints.firstLoad())}${running}`;
    }
    if (!last) return this.intro;
    const what = kindLabel(last.kind).toLowerCase();
    if (last.status === 'running') return t('An update of {what} is running now.', { what });
    return `${t('The last update of {what} ran {ago}.', { what, ago: formatAgo(last.started_at) })} ${updateOutcome(last)}`;
  });

  protected readonly lastStatus = computed(() => runStatusLabel(this.last()?.status));
  protected readonly lastAgo = computed(() => formatAgo(this.last()?.started_at));

  constructor() {
    // Each timed reload of the lead refreshes every panel, so nothing needs a Refresh button.
    let seen: number | null = null;
    effect(() => {
      const at = this.auto.updatedAt();
      if (at === null) return;
      if (seen !== null && at !== seen) {
        if (this.panelsFresh) this.panelsFresh = false;
        else untracked(() => this.refreshPanels());
      }
      seen = at;
    });
  }

  /** Move to the updates table. */
  protected goToRuns(): void {
    const runs = this.host.nativeElement.querySelector('#runs-title') as HTMLElement | null;
    runs?.scrollIntoView({ block: 'start' });
  }

  protected pickTicker(ticker: string): void {
    this.ticker.set(ticker);
    this.showPrices();
  }

  protected pickSeries(pick: CoveragePick): void {
    this.ticker.set(pick.ticker);
    this.interval.set(pick.interval);
    this.showPrices();
  }

  /**
   * Below desktop the prices sit under Coverage and Instruments, out of
   * sight. Picking a ticker brings its prices into view.
   */
  private showPrices(): void {
    if (typeof window === 'undefined' || window.matchMedia?.('(min-width: 1100px)').matches) return;
    const prices = this.host.nativeElement.querySelector('#price-title') as HTMLElement | null;
    prices?.scrollIntoView?.({ block: 'start' });
  }

  /** Set when the panels were just read again, so the lead's reload skips them once. */
  private panelsFresh = false;

  /** After a data update: the lead and every panel read again. */
  protected refresh(): void {
    this.refreshPanels();
    this.panelsFresh = true;
    this.auto.refresh();
  }

  private refreshPanels(): void {
    this.refreshKey.update((n) => n + 1);
    this.search()?.reload();
    this.intervalInfo.reload();
  }
}
