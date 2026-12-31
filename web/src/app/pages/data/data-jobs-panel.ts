import { ChangeDetectionStrategy, Component, inject, input, resource } from '@angular/core';

import { MarketService } from '../../api/market.service';
import type { DataJobView } from '../../api/models';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepRows, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/** "Worked", "Nothing to do" or "Failed" for a scheduled job's newest run. */
export function dataJobOutcome(status: string | null): string {
  switch (status) {
    case null:
      return t('Not run yet');
    case 'succeeded':
      return t('Worked');
    case 'skipped':
      return t('Nothing to do');
    default:
      return t('Failed');
  }
}

/**
 * How long ago each scheduled data job last worked: prices, splits and
 * dividends, universes, calendars, borrow rates (REQ-DATA-FRESH-9).
 */
@Component({
  selector: 'app-data-jobs-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, ErrorState, RefreshNote, LoadingState],
  template: `
    <section class="panel section-flush" aria-labelledby="jobs-title">
      <header class="section-head">
        <h2 id="jobs-title">{{ 'Scheduled updates' | t }}</h2>
      </header>
      @if (rows() && list.error()) {
        <app-refresh-note [at]="readAt()" (retry)="list.reload()" />
      }
      @if (rows() ? null : list.error(); as err) {
        <app-error-state
          [title]="'Could not load the scheduled updates' | t"
          [error]="err"
          (retry)="list.reload()"
        />
      } @else if (rows(); as jobs) {
        <app-data-table
          urlKey="jobs"
          [caption]="'Each scheduled data job and when it last worked' | t"
          [rows]="jobs"
          [columns]="columns"
          [rowKey]="key"
          [pageSize]="0"
          [initialSort]="null"
          density="compact"
          [empty]="{
            title: ('No scheduled updates' | t),
            message: ('The scheduler is off on this server.' | t),
          }"
        />
      } @else {
        <app-loading-state [label]="'Loading the scheduled updates' | t" [rows]="3" />
      }
    </section>
  `,
})
export class DataJobsPanel {
  private readonly market = inject(MarketService);

  /** Bump to read again. */
  readonly refresh = input(0);

  protected readonly list = resource({
    params: () => this.refresh(),
    loader: () => this.market.dataJobs(),
  });
  protected readonly rows = keepRows(this.list);
  protected readonly readAt = loadedAt(this.list);

  protected readonly columns: TableColumn<DataJobView>[] = [
    {
      key: 'title',
      label: msg('What'),
      value: (j) => t(j.title),
      mobile: 'title',
      priority: 1,
      wrap: true,
    },
    {
      key: 'last_success_at',
      label: msg('Last worked'),
      display: (j) => formatAgo(j.last_success_at),
      missing: msg('Never'),
      mobile: 'figure',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'last_status',
      label: msg('Newest run'),
      value: (j) => dataJobOutcome(j.last_status),
      mobile: 'inline',
      hoist: 'never',
    },
    {
      key: 'last_run_at',
      label: msg('Ran at'),
      display: (j) => formatDateTime(j.last_run_at),
      missing: msg('Not run yet'),
      mobile: 'hide',
      hoist: 'never',
    },
  ];
  protected readonly key = (j: DataJobView) => j.job;
}

/** The titles the server sends, marked so each has its Greek text. */
export const DATA_JOB_TITLES = [
  msg('Prices'),
  msg('Splits, dividends and company details'),
  msg('Universes'),
  msg('Calendars'),
  msg('Borrow rates'),
  msg('Backfill top-up'),
  msg('Option chains'),
  msg('Analyst estimates'),
];
