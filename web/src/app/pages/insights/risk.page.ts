import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import { InsightsService } from '../../api/insights.service';
import type { RiskSnapshotView } from '../../api/models';
import { RiskService } from '../../api/risk.service';
import { SystemService } from '../../api/system.service';
import { formatMoney, formatNumber, formatPercent } from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import type { ChartSeries } from '../../shared/chart/chart-engine';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { strategyDisplayName } from '../../shared/strategy-names';
import { LeftOutNote, STALE_FIGURES, STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { SessionService } from '../../core/auth/session.service';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { AsOf, EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { GreeksCard } from './greeks-card';
import { InsightsNav } from './insights-nav';
import { type LimitRow, STATUS_TEXT, limitRows, noLimitText } from './limit-rows';
import { leftOutTexts } from './unpriced';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BookStamp } from '../../shared/ui/book-stamp';

const HISTORY_PAGE = 20;
/** Days drawn on the chart (the route's page limit). */
const CHART_DAYS = 200;

/** Below this Kupiec p-value the misses are more than bad luck. */
const KUPIEC_ALARM = 0.05;

const NORMAL = msg('(about 1 in 20 is normal).');

/**
 * How many days were worse than the 95% VaR said, in words, plus a plain
 * warning when the Kupiec test says that is more than bad luck. No ratio,
 * no raw p-value.
 */
export function violationText(count: number, ratio: number | null, kupiec: number | null): string {
  const expected = t(NORMAL);
  const head =
    count === 0
      ? t('No day was worse than expected {normal}', { normal: expected })
      : count === 1
        ? t('1 day was worse than expected {normal}', { normal: expected })
        : t('{n} days were worse than expected {normal}', {
            n: formatNumber(count, { digits: 0 }),
            normal: expected,
          });
  const alarm = kupiec != null && kupiec < KUPIEC_ALARM && (ratio ?? 0) > 1;
  const tail = alarm ? ` ${t('That is more often than chance explains.')}` : '';
  return `${head}${tail}`;
}

/**
 * Risk of the picked portfolio: each measure against the limit it trades
 * under (your own limits where they are stricter), today's VaR and ES with
 * how often the model was wrong, each strategy's part with its alpha-decay
 * check, and the daily history.
 */

@Component({
  selector: 'app-risk-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    GuardedSection,
    BookStamp,
    TranslatePipe,
    RouterLink,
    PageHeader,
    InsightsNav,
    GreeksCard,
    DataTable,
    TableCell,
    HelpTip,
    TimeSeriesChart,
    UpdatedAgo,
    LoadingState,
    AsOf,
    EmptyState,
    ErrorState,
    NoBook,
    StaleNote,
    LeftOutNote,
    PermissionNote,
  ],
  templateUrl: './risk.page.html',
  styleUrl: './risk.page.scss',
})
export class RiskPage {
  private readonly riskApi = inject(RiskService);
  private readonly insightsApi = inject(InsightsService);
  private readonly systemApi = inject(SystemService);
  private readonly portfolioCtx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  /** A viewer sets no limits, so no link offers it (REQ-BOOKS-ROLE-2). */
  protected readonly canManage = computed(() => this.session.can('portfolio.manage'));
  protected readonly changeAction = msg('Change your limits');
  protected readonly setAction = msg('Set a stricter limit');

  /** With no portfolio at all (UX-13) nothing asks for one. */
  protected readonly book = computed(() => bookState(this.portfolioCtx));
  protected readonly portfolioId = computed(() => this.portfolioCtx.selectedId());
  private readonly bookParams = computed(() =>
    this.book() === 'ready' ? { portfolio: this.portfolioCtx.selectedId() } : undefined,
  );
  protected readonly staleText = STALE_FIGURES;
  protected readonly staleRate = STALE_RATE;
  protected readonly live = keeping(
    resource({
      params: () => this.bookParams(),
      loader: () => this.riskApi.live(),
    }),
  );
  protected readonly insights = keeping(
    resource({
      params: () => this.bookParams(),
      loader: () => this.insightsApi.get(),
    }),
  );
  protected readonly policy = resource({ loader: () => this.systemApi.riskPolicy() });
  /** Your own limits on top of the system's; when it fails the system limits still show. */
  protected readonly mine = resource({ loader: () => this.riskApi.myLimits() });

  protected readonly chart = keeping(
    resource({
      params: () => this.bookParams(),
      loader: () => this.riskApi.snapshots({ limit: CHART_DAYS }),
    }),
  );
  protected readonly historyOffset = queryPage(
    'history-page',
    HISTORY_PAGE,
    this.portfolioCtx.selectedId,
    () => this.portfolioCtx.settled(),
  );
  protected readonly history = keeping(
    resource({
      params: () =>
        this.book() === 'ready'
          ? {
              portfolio: this.portfolioCtx.selectedId(),
              limit: HISTORY_PAGE,
              offset: this.historyOffset(),
            }
          : undefined,
      loader: ({ params }) =>
        this.riskApi.snapshots({ limit: params.limit, offset: params.offset }),
    }),
  );
  protected readonly historyPage = keepLatest(this.history, this.portfolioCtx.selectedId);
  protected readonly historyPageSize = HISTORY_PAGE;

  protected readonly auto = autoRefresh(() => [this.live, this.insights, this.chart, this.history]);

  /** Limits need the policy, plus insights and live risk for the readings. */
  protected readonly limitsLoading = computed(
    () =>
      (!this.policy.hasValue() && !this.policy.error()) ||
      (!this.mine.hasValue() && !this.mine.error()),
  );
  protected readonly rows = computed<LimitRow[]>(() => {
    const system = this.policy.hasValue() ? this.policy.value() : null;
    const effective = this.mine.hasValue() ? this.mine.value().effective : system;
    return limitRows(this.insights.hasValue() ? this.insights.value() : null, effective, system);
  });
  /** What the readings leave out for want of a price or an exchange rate. */
  protected readonly partial = computed(() => {
    if (!this.insights.hasValue()) return [];
    const v = this.insights.value();
    const currency = v.risk.flow_fx_missing;
    if (!currency) return leftOutTexts(v);
    const flow = t(
      'The drawdown is left out until an exchange rate for a {currency} deposit or withdrawal is loaded.',
      { currency },
    );
    return [...leftOutTexts(v), flow];
  });
  /** Only the measures that have a limit get a row. */
  protected readonly limited = computed(() => this.rows().filter((r) => r.status !== 'none'));
  /** The rest, folded into one sentence. */
  protected readonly noLimit = computed(() => noLimitText(this.rows()));
  /** At least one row follows your own, stricter limit. */
  protected readonly anyYours = computed(() => this.rows().some((r) => r.yours));
  /** Buys under your smallest order size are skipped: said once under the limits. */
  protected readonly smallestOrder = computed(() => {
    const v = this.mine.hasValue() ? this.mine.value().effective.min_order_notional : null;
    return v ? formatMoney(v, { currency: this.bookCurrency() }) : null;
  });
  /** Limits on an amount are in the portfolio's own currency. */
  private readonly bookCurrency = computed(() => this.portfolioCtx.current()?.base_currency);
  /** Limits near or over, for the strip and the standfirst. */
  protected readonly pressed = computed(
    () => this.limited().filter((r) => r.status === 'near' || r.status === 'over').length,
  );

  /** "2 of 8 limits are near or over. A bad day could cost 2.1% of the value." */
  protected readonly standfirst = computed(() => {
    const fallback = t(
      'How close your portfolio is to its limits and how much a bad day could cost.',
    );
    const total = this.limited().length;
    if (!total || !this.insights.hasValue()) return fallback;
    const n = this.pressed();
    // A limit with no reading is neither clear nor pressed: it is said on its own.
    const unread = this.limited().filter((r) => r.status === 'unknown').length;
    const parts: string[] = [];
    if (n)
      parts.push(
        n === 1
          ? t('{n} of {total} limits is near or over.', { n, total })
          : t('{n} of {total} limits are near or over.', { n, total }),
      );
    if (unread)
      parts.push(
        unread === 1
          ? t('{n} of {total} limits has no reading.', { n: unread, total })
          : t('{n} of {total} limits have no reading.', { n: unread, total }),
      );
    // With holdings left out, a clear limit is only as clear as what was counted.
    if (!parts.length && !this.partial().length)
      parts.push(t('All {total} limits are clear.', { total }));
    const b = this.live.hasValue() ? this.live.value().portfolio : null;
    if (b?.var_95 != null)
      parts.push(t('A bad day could cost {share} of the value.', { share: this.loss(b.var_95) }));
    return parts.join(' ') || fallback;
  });

  protected readonly statusText = STATUS_TEXT;
  protected readonly yoursText = msg(
    "Rows marked Your limit follow your own limits, stricter than the system's.",
  );
  protected readonly meterWidth = (r: LimitRow) =>
    `${Math.min(1, Math.max(0, r.usage ?? 0)) * 100}%`;

  protected readonly pct = (value: number | null | undefined) =>
    formatPercent(value, { digits: 2 });
  /** A loss as a positive share with one decimal, the same on Insights. */
  protected readonly loss = (value: number | null | undefined) =>
    formatPercent(value == null ? value : Math.abs(value), { digits: 1 });
  /** The book's own currency, the one its value and cash are kept in. */
  private readonly currency = computed(() =>
    this.insights.hasValue() ? this.insights.value().currency : null,
  );
  protected readonly money = (value: number | null | undefined) =>
    formatMoney(value, { currency: this.currency() });
  protected readonly violationText = violationText;

  protected readonly chartSeries = computed<ChartSeries[]>(() => {
    const rows = this.chart.hasValue() ? [...this.chart.value().items].reverse() : [];
    return [
      {
        id: 'var95',
        label: t('Likely worst day (1 in 20)'),
        kind: 'line',
        color: 'primary',
        format: 'percent',
        points: rows
          .filter((r) => r.var_95 != null)
          .map((r) => ({ time: r.as_of, value: r.var_95! })),
      },
      {
        id: 'es95',
        label: t('Average of the worst days'),
        kind: 'line',
        color: 'muted',
        format: 'percent',
        points: rows
          .filter((r) => r.es_95 != null)
          .map((r) => ({ time: r.as_of, value: r.es_95! })),
      },
      {
        id: 'loss',
        label: t("Day's loss"),
        kind: 'area',
        color: 'loss',
        pane: 1,
        format: 'percent',
        points: rows
          .filter((r) => r.realized_return != null)
          .map((r) => ({ time: r.as_of, value: -r.realized_return! })),
      },
    ];
  });
  protected readonly chartDays = computed(() =>
    this.chart.hasValue() ? this.chart.value().items.length : 0,
  );
  protected readonly chartSummary = computed(() => {
    const items = this.chart.hasValue() ? this.chart.value().items : [];
    const last = items[0];
    const first = items.at(-1);
    if (!last || !first) return null;
    const misses = items.filter((r) => r.violation_95).length;
    return t(
      'Likely worst day from {start} to {end}, latest {share} of value. A real day was worse on {misses} of {days} days.',
      {
        start: first.as_of,
        end: last.as_of,
        share: this.loss(last.var_95),
        misses,
        days: items.length,
      },
    );
  });

  protected readonly sleeveColumns: TableColumn<RiskSnapshotView>[] = [
    {
      key: 'strategy_id',
      label: msg('Strategy'),
      mobile: 'title',
      value: (r) => (r.strategy_id ? strategyDisplayName(r.strategy_id) : t('Whole portfolio')),
    },
    {
      key: 'value',
      label: msg('Value'),
      format: 'money',
      mobile: 'figure',
      currency: () => this.currency(),
    },
    { key: 'var_95', label: msg('Likely worst day'), format: 'percent', help: 'var' },
    {
      key: 'es_95',
      label: msg('Average worst day'),
      format: 'percent',
      help: 'expected_shortfall',
      mobile: 'hide',
    },
    {
      key: 'decayed',
      label: msg('Edge'),
      help: 'alpha_decay',
      hoist: 'never',
      value: (r) => (r.decayed ? t('Fading') : t('Holding up')),
    },
    // Why the edge is fading: a sentence, in the row detail.
    { key: 'decay_reason', label: msg('Why it is fading'), priority: 3, group: msg('Edge') },
  ];
  protected readonly sleeveKey = (r: RiskSnapshotView) => r.strategy_id ?? 'portfolio';

  protected readonly historyColumns: TableColumn<RiskSnapshotView>[] = [
    {
      key: 'as_of',
      label: msg('Day'),
      format: 'date',
      mobile: 'title',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'value',
      label: msg('Value'),
      format: 'money',
      mobile: 'figure',
      currency: () => this.currency(),
    },
    {
      key: 'realized_return',
      label: msg('Return'),
      format: 'signedPercent',
      tone: true,
      mobile: 'figure',
      priority: 1,
    },
    { key: 'var_95', label: msg('Likely worst day'), format: 'percent', help: 'var' },
    {
      key: 'es_95',
      label: msg('Average worst day'),
      format: 'percent',
      help: 'expected_shortfall',
      mobile: 'hide',
    },
    { key: 'violation_95', label: msg('Worse than expected'), format: 'yesNo' },
  ];
  protected readonly historyKey = (r: RiskSnapshotView) => `${r.as_of}:${r.strategy_id ?? ''}`;
}
