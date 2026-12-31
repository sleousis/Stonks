import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { EngineView } from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { StreamService } from '../../api/stream.service';
import {
  formatAgo,
  formatDateTime,
  formatMoney,
  formatNumber,
  formatPercent,
  toneClass,
} from '../../core/format/format';
import { PortfolioContextService, liveIn } from '../../core/portfolio/portfolio-context.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EngineControlPanel } from './engine-control-panel';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { GuideLink } from '../../shared/ui/guide-link';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import {
  type PnlLine,
  announcementFor,
  engineServes,
  engineState,
  errorLines,
  idleState,
  latencySummary,
  latencyText,
  secondsText,
  staleMarksText,
  silentFeedWords,
  streamWords,
} from './live-state';
import { AdminDetail } from '../../shared/ui/admin-detail';

/** The engine decides every minute, so read along more often than other pages. */
export const LIVE_REFRESH_MS = 15_000;

/**
 * Intraday engine: is the intraday engine running, is its price stream
 * connected, how fast does it decide, and did the silent-engine alarm go
 * off. Below it, each of your portfolios' intraday P&L from the engine's
 * live marks (`GET /api/risk/intraday`), when those rows are kept.
 */
@Component({
  selector: 'app-live-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    AdminDetail,
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    GuideLink,
    StatusPill,
    ModeStamp,
    EmptyState,
    ErrorState,
    LoadingState,
    UpdatedAgo,
    EngineControlPanel,
  ],
  templateUrl: './live.page.html',
  styleUrl: './live.page.scss',
})
export class LivePage {
  private readonly api = inject(StreamService);
  private readonly portfolios = inject(PortfolioContextService);

  protected readonly status = keeping(resource({ loader: () => this.api.status() }));

  /**
   * Your portfolios' latest intraday rows, read only while they are kept and
   * once the portfolio list has answered, so no line shows before its stamp.
   */
  protected readonly pnl = keeping(
    resource({
      params: () =>
        this.status.hasValue() &&
        this.status.value().intraday_pnl.available &&
        bookState(this.portfolios) !== 'pending'
          ? { list: this.portfolios.options() }
          : undefined,
      loader: ({ params }) => this.loadPnl(params.list),
    }),
    () => this.portfolios.options(),
  );

  protected readonly auto = autoRefresh(() => [this.status, this.pnl], {
    everyMs: LIVE_REFRESH_MS,
  });

  protected readonly engines = computed<EngineView[]>(() =>
    this.status.hasValue() ? this.status.value().engines : [],
  );
  protected readonly troubled = computed(
    () => this.engines().filter((e) => engineState(e).tone === 'negative').length,
  );

  /** Why no engine runs: turned off, nothing to trade, refused or waiting. */
  protected readonly idle = computed(() =>
    this.status.hasValue() ? idleState(this.status.value()) : null,
  );

  /** The new state in words, set only when it changed since the last read. */
  protected readonly announcement = signal('');
  private announced: string | null = null;

  constructor() {
    effect(() => {
      if (!this.status.hasValue()) return;
      const now = announcementFor(this.status.value());
      if (this.announced !== null && this.announced !== now) this.announcement.set(now);
      this.announced = now;
    });
  }

  protected readonly state = engineState;
  protected readonly streamWords = streamWords;
  protected readonly silentFeeds = silentFeedWords;
  protected readonly seconds = secondsText;
  protected readonly latency = latencyText;
  protected readonly latencySummary = latencySummary;
  protected readonly errors = errorLines;
  protected readonly stale = staleMarksText;
  protected readonly tone = toneClass;
  protected readonly count = (n: number) => formatNumber(n, { digits: 0 });
  protected readonly money = (n: number, portfolioId: string) =>
    formatMoney(n, { currency: this.currencyOf(portfolioId), signed: true });
  protected readonly plainMoney = (n: number, portfolioId: string) =>
    formatMoney(n, { currency: this.currencyOf(portfolioId) });
  protected readonly percent = (n: number | null | undefined) =>
    formatPercent(n ?? null, { signed: true });

  /** Engines lead with what they serve: paper or real-money books, and the market (F123). */
  protected readonly serves = engineServes;

  /** A book's currency. The line of a server without a portfolio list has none. */
  private currencyOf(id: string): string | null {
    return this.portfolios.options().find((p) => p.id === id)?.base_currency ?? null;
  }

  /**
   * A portfolio trades real money: its line gets the LIVE stamp and brass (F9).
   * So does one the list cannot speak for, unless you have no portfolio at all.
   */
  protected isLive(id: string): boolean {
    return liveIn(this.portfolios.options(), id) ?? !this.portfolios.noBook();
  }

  /** The portfolio's stage, for the stamp's words (BROKER PAPER). */
  protected stageOf(id: string): string | null {
    return this.portfolios.options().find((p) => p.id === id)?.live_stage ?? null;
  }

  /** One sentence from the data under the title. */
  protected readonly standfirst = computed(() => {
    if (!this.status.hasValue()) return t('Its price stream and how fast it decides.');
    const list = this.engines();
    if (this.status.value().engine_state === 'off') {
      return t('No engine runs. Intraday trading is off.');
    }
    if (this.idle()) return t('No engine runs.');
    const trouble = this.troubled();
    const lead =
      list.length === 1
        ? t('1 engine reports.')
        : t('{n} engines report.', { n: formatNumber(list.length, { digits: 0 }) });
    if (trouble) {
      return `${lead} ${
        trouble === 1 ? t('One needs a look.') : t('{n} need a look.', { n: trouble })
      }`;
    }
    const last = list
      .map((e) => e.last_dispatch_at)
      .filter((v): v is string => !!v)
      .sort()
      .at(-1);
    return last
      ? `${lead} ${t('The last minute was processed {ago}.', { ago: formatAgo(last) })}`
      : `${lead} ${t('No minute has been processed yet.')}`;
  });

  /**
   * P&L today per portfolio as bars either side of zero, each scaled to the
   * largest in its own currency: 100 euros and 100 yen never share a length.
   */
  protected readonly chart = computed(() => {
    if (!this.pnl.hasValue()) return [];
    const rows = this.pnl
      .value()
      .filter((l) => l.row)
      .map((l) => ({
        id: l.id,
        name: l.name,
        value: l.row!.pnl,
        currency: this.currencyOf(l.id),
      }));
    const top = new Map<string | null, number>();
    for (const r of rows) {
      top.set(r.currency, Math.max(top.get(r.currency) ?? 0, Math.abs(r.value)));
    }
    return rows.map((r) => {
      const most = top.get(r.currency) ?? 0;
      return { ...r, width: most > 0 ? (Math.abs(r.value) / most) * 100 : 0 };
    });
  });
  protected readonly chartSummary = computed(
    () =>
      `${t('P&L today by portfolio:')} ` +
      this.chart()
        .map((b) => `${b.name} ${this.money(b.value, b.id)}`)
        .join(', '),
  );

  protected ago(at: string | null | undefined): string {
    return at ? formatAgo(at) : t('Never');
  }

  protected at(at: string | null | undefined): string {
    return at ? formatDateTime(at) : '';
  }

  protected when(at: string | null | undefined): string {
    return at ? `${formatAgo(at)}, ${formatDateTime(at)}` : t('Never');
  }

  protected refresh(): void {
    this.auto.refresh();
  }

  /** One line per portfolio. With no list yet, the default portfolio. */
  private async loadPnl(list: readonly PortfolioRef[]): Promise<PnlLine[]> {
    const targets = list.length
      ? list.map((p) => ({ id: p.id, name: p.name, query: p.id }))
      : [{ id: 'default', name: t('Your portfolio'), query: undefined }];
    return Promise.all(
      targets.map(async (t) => {
        try {
          return { id: t.id, name: t.name, row: await this.api.latestPnl(t.query), failed: false };
        } catch {
          return { id: t.id, name: t.name, row: null, failed: true };
        }
      }),
    );
  }
}
