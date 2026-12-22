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
import { formatDate, formatDateTime } from '../../core/format/format';
import { traderChecks } from '../../shared/golive-checks';
import { STATUS_WORDS } from '../../shared/governance-labels';
import { splitMetrics } from '../../shared/metrics';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { PrintService } from '../../shared/print.service';
import { Disclaimer } from '../../shared/ui/disclaimer';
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
import { curveSeries, curveSummary, resultTiles } from './tearsheet-data';
import { changeActor, testedOver, utcTime } from './strategy-format';
import { earlyWords, quotable } from '../../shared/strategy-figures';
import { keepLoaded } from '../../shared/ui/data-table/keep-latest';
import { FiguresNote } from '../../shared/ui/figures-note';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { neededReports, testLabel } from '../../shared/lab-results/survival-tests';
import { strategyDisplayName, strategyKindName } from '../../shared/strategy-names';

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
    FiguresNote,
    RefreshNote,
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
    Disclaimer,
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

  /** The last answer stays when a refresh fails (REQ-STRAT-STATE-6). */
  protected readonly shown = keepLoaded(this.sheet, this.id);

  /** The kind as a name ("Buy and hold"), never the class ("BuyAndHold", M6). */
  protected readonly cls = computed(() =>
    this.shown() ? strategyKindName(this.shown()!.strategy.class_path) : '',
  );
  protected readonly statusWord = computed(() =>
    this.shown() ? t(STATUS_WORDS[this.shown()!.strategy.status]) : '',
  );
  protected readonly tiles = computed(() => {
    const sheet = this.shown();
    return sheet ? resultTiles(sheet) : [];
  });
  /** Where and when the robustness tests ran (REQ-UX-DATA-5). */
  protected readonly testedOver = computed(() => testedOver(this.shown()?.strategy.provenance));
  protected readonly series = computed(() =>
    this.shown() ? curveSeries(this.shown()!.curve, this.shown()!.currency) : [],
  );
  protected readonly summary = computed(() =>
    this.shown() ? curveSummary(this.shown()!.curve, !quotable(this.shown()!.figures)) : null,
  );
  /** A name to read, not the registry id (UX-27). */
  protected readonly displayName = computed(() =>
    strategyDisplayName(this.id(), {
      starter: this.shown()?.strategy.starter ?? null,
      name: this.shown()?.strategy.name ?? null,
    }),
  );
  protected readonly tests = computed(() =>
    this.shown()
      ? this.shown()!.strategy.survival_reports.map((r) => ({
          id: r.test_id,
          label: testLabel(r.test_id),
          passed: r.passed,
          notNeeded: !!r.not_needed,
          notes: r.notes,
          figures: splitMetrics(r.test_id, r.metrics).key,
        }))
      : [],
  );
  protected readonly checks = computed(() => {
    const g = this.shown()?.golive ?? null;
    return g ? traderChecks(g) : null;
  });
  protected readonly golive = computed(() => goliveLabel(this.shown()?.golive?.passed));
  /** One plain verdict on top, like the strategy page (F33). */
  protected readonly verdict = computed<Verdict | null>(() => {
    if (!this.shown()) return null;
    const s = this.shown()!;
    const reports = neededReports(s.strategy.survival_reports);
    return strategyVerdict({
      status: s.strategy.status,
      golive: s.golive,
      trial: {
        total_return: s.paper.total_return ?? null,
        max_drawdown: s.paper.max_drawdown ?? null,
        days: s.paper.days,
        too_early: s.figures.too_early,
      },
      tests: reports.length
        ? { passed: reports.filter((r) => r.passed).length, total: reports.length }
        : null,
    });
  });
  protected readonly history = computed<StatusChangeView[]>(() =>
    this.shown() ? [...this.shown()!.status_history].reverse() : [],
  );

  protected readonly tradeColumns: TableColumn<ShadowDecisionView>[] = [
    { key: 'as_of', label: msg('Date'), format: 'date', mobile: 'title' },
    { key: 'side', label: msg('Side'), sortable: false },
    { key: 'ticker', label: msg('Ticker') },
    { key: 'quantity', label: msg('Qty'), format: 'quantity' },
    { key: 'price', label: msg('Price'), format: 'price', currency: (d) => d.currency },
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

  protected readonly early = earlyWords;
  protected readonly utc = utcTime;
  protected readonly actor = changeActor;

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
