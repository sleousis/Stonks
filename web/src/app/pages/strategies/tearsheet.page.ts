import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { ShadowDecisionView, StatusChangeView } from '../../api/models';
import { StrategiesService } from '../../api/strategies.service';
import {
  MISSING,
  formatDate,
  formatDateTime,
  formatNumber,
  formatPercent,
} from '../../core/format/format';
import { traderChecks } from '../../shared/golive-checks';
import { STATUS_WORDS } from '../../shared/governance-labels';
import { splitMetrics } from '../../shared/metrics';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { PrintService } from '../../shared/print.service';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { MonthlyReturns } from '../../shared/ui/monthly-returns';
import { PageHeader } from '../../shared/ui/page-header';
import { SideTag } from '../../shared/ui/side-tag';
import { StatTile } from '../../shared/ui/stat-tile';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { StrategyVerdict } from '../../shared/ui/strategy-verdict';
import { type Verdict, strategyVerdict } from '../../shared/strategy-verdict';
import { goliveLabel } from './views/ranked-view';
import { DAYS_FOR_RATIOS, TOO_EARLY, curveSeries, curveSummary } from './tearsheet-data';
import { testLabel } from '../../shared/lab-results/survival-tests';
import { strategyDisplayName, strategyKindName } from '../../shared/strategy-names';

const NA = MISSING;

/**
 * One strategy on one page, printable: its verdict, its trial result (figures, value curve and
 * drawdown, monthly returns), recent test book trades, the robustness
 * tests from its lab run, the approval check and its status history. The
 * strategy page shows the same on its tabs; this is the version to print.
 * "Download PDF" prints it through the browser (Save as PDF) with the print
 * stylesheet: content only, on white.
 */
@Component({
  selector: 'app-tearsheet-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    StatTile,
    TimeSeriesChart,
    MonthlyReturns,
    DataTable,
    TableCell,
    SideTag,
    StatusPill,
    StrategyVerdict,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  templateUrl: './tearsheet.page.html',
  styleUrl: './tearsheet.page.scss',
})
export class TearsheetPage {
  /** Route param `/strategies/:id/tearsheet`. */
  readonly id = input.required<string>();
  private readonly api = inject(StrategiesService);
  private readonly printer = inject(PrintService);

  protected readonly sheet = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.api.tearSheet(params.id),
  });

  /** The kind as a name ("Buy and hold"), never the class ("BuyAndHold", M6). */
  protected readonly cls = computed(() =>
    this.sheet.hasValue() ? strategyKindName(this.sheet.value().strategy.class_path) : '',
  );
  protected readonly statusWord = computed(() =>
    this.sheet.hasValue() ? t(STATUS_WORDS[this.sheet.value().strategy.status]) : '',
  );
  protected readonly tiles = computed(() => {
    if (!this.sheet.hasValue()) return [];
    const p = this.sheet.value().paper;
    const pct = (v: number | null | undefined, signed = false) =>
      v === null || v === undefined ? NA : formatPercent(v, { signed });
    const num = (v: number | null | undefined) =>
      v === null || v === undefined ? NA : formatNumber(v, { digits: 2 });
    // Ratios over a few weeks say nothing: CAGR +109% after 10 days (R09).
    // How many settings the lab ever tried for it: a Sharpe never stands without it (P2).
    const tried = this.sheet.value().strategy.n_trials;
    const early = p.days < DAYS_FOR_RATIOS;
    return [
      { label: msg('Total return'), value: pct(p.total_return, true), help: 'total_return' },
      { label: 'CAGR', value: early ? t(TOO_EARLY) : pct(p.cagr, true), help: 'cagr' },
      { label: 'Sharpe', value: early ? t(TOO_EARLY) : num(p.sharpe), help: 'sharpe' },
      {
        label: msg('Settings tried'),
        value: tried ? formatNumber(tried) : NA,
        help: 'trials',
      },
      { label: 'Sortino', value: early ? t(TOO_EARLY) : num(p.sortino), help: 'sortino' },
      { label: msg('Worst drop'), value: pct(p.max_drawdown), help: 'max_drawdown' },
      { label: msg('Volatility'), value: pct(p.volatility), help: 'volatility' },
      { label: msg('Days on trial'), value: formatNumber(p.days), help: false as const },
      {
        label: msg('Trades'),
        value: formatNumber(p.trades + this.sheet.value().book_trades),
        help: false as const,
      },
    ];
  });
  protected readonly series = computed(() =>
    this.sheet.hasValue() ? curveSeries(this.sheet.value().curve) : [],
  );
  protected readonly summary = computed(() =>
    this.sheet.hasValue() ? curveSummary(this.sheet.value().curve) : null,
  );
  /** A name to read, not the registry id (UX-27). */
  protected readonly displayName = computed(() =>
    strategyDisplayName(this.id(), {
      starter: this.sheet.hasValue() ? this.sheet.value().strategy.starter : null,
      name: this.sheet.hasValue() ? this.sheet.value().strategy.name : null,
    }),
  );
  protected readonly tests = computed(() =>
    this.sheet.hasValue()
      ? this.sheet.value().strategy.survival_reports.map((r) => ({
          id: r.test_id,
          label: testLabel(r.test_id),
          passed: r.passed,
          notes: r.notes,
          figures: splitMetrics(r.test_id, r.metrics).key,
        }))
      : [],
  );
  protected readonly checks = computed(() => {
    const g = this.sheet.hasValue() ? this.sheet.value().golive : null;
    return g ? traderChecks(g) : null;
  });
  protected readonly golive = computed(() =>
    goliveLabel(this.sheet.hasValue() ? this.sheet.value().golive?.passed : null),
  );
  /** One plain verdict on top, like the strategy page (F33). */
  protected readonly verdict = computed<Verdict | null>(() => {
    if (!this.sheet.hasValue()) return null;
    const s = this.sheet.value();
    const reports = s.strategy.survival_reports;
    return strategyVerdict({
      status: s.strategy.status,
      golive: s.golive,
      trial: {
        total_return: s.paper.total_return ?? null,
        max_drawdown: s.paper.max_drawdown ?? null,
        days: s.paper.days,
      },
      tests: reports.length
        ? { passed: reports.filter((r) => r.passed).length, total: reports.length }
        : null,
    });
  });
  protected readonly history = computed<StatusChangeView[]>(() =>
    this.sheet.hasValue() ? [...this.sheet.value().status_history].reverse() : [],
  );

  protected readonly tradeColumns: TableColumn<ShadowDecisionView>[] = [
    { key: 'as_of', label: msg('Date'), format: 'date', mobile: 'title' },
    { key: 'side', label: msg('Side'), sortable: false },
    { key: 'ticker', label: msg('Ticker') },
    { key: 'quantity', label: msg('Qty'), format: 'number' },
    { key: 'price', label: msg('Price'), format: 'money' },
    { key: 'status', label: msg('Status'), mobile: 'hide' },
  ];
  protected readonly tradeKey = (d: ShadowDecisionView) => String(d.id);

  /** The day under the printed title. */
  protected readonly printedOn = computed(() => formatDate(new Date().toISOString()));

  /** "Download PDF": the browser's print dialog, where you pick Save as PDF. */
  protected print(): void {
    void this.printer.print();
  }

  protected day(v: string | null | undefined): string {
    return formatDate(v);
  }

  protected when(v: string): string {
    return formatDateTime(v);
  }

  /**
   * A status change in words (R21): "On trial to Approved", "Added as On
   * trial" for the first status, and nothing when the row only has a reason.
   */
  protected move(from: string | null, to: string | null): string {
    const word = (s: string) => {
      const known = STATUS_WORDS[s as keyof typeof STATUS_WORDS];
      return known ? t(known) : s;
    };
    if (!to) return '';
    return from
      ? t('{from} to {to}', { from: word(from), to: word(to) })
      : t('Added as {status}', { status: word(to) });
  }
}
