import { ChangeDetectionStrategy, Component, inject, resource } from '@angular/core';

import type { QualityDayView } from '../../api/models';
import { OperationsService } from '../../api/operations.service';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { autoRefresh } from '../../shared/auto-refresh';
import { FirstView } from '../../shared/first-view';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepLoaded, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { humanize } from '../../shared/ui/param-form/param-spec';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { SET_ASIDE_REASON } from './set-aside-panel';

/** How many days the table looks back. */
export const QUALITY_DAYS = 30;

/** A warning about a whole price series, in plain words. */
export const SERIES_WARNING: Readonly<Record<string, string>> = {
  extreme_move: msg('A very large move that held'),
  calendar_gap: msg('Trading days are missing'),
  stale_series: msg('The prices stopped'),
  flat_price_streak: msg('The same price for many days'),
  zero_volume_streak: msg('No trades for many days'),
  no_data: msg('The source sent nothing'),
  unconfirmed_split: msg('A split the prices do not show'),
  unrecorded_split: msg('A jump that looks like a split'),
  stale_bulk_day: msg('The source sent an old day'),
  schema_drift: msg('The source changed its format'),
  volume_drop: msg('Far fewer tickers than usual'),
  not_served: msg('The source does not have this data'),
};

/** "The high is below the low 2, A price is missing 1": most frequent first. */
export function countsText(
  counts: Readonly<Record<string, number>> | undefined,
  words: Readonly<Record<string, string>>,
): string {
  return Object.entries(counts ?? {})
    .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
    .map(([code, n]) => `${t(words[code] ?? humanize(code))}: ${formatNumber(n, { digits: 0 })}`)
    .join(', ');
}

/**
 * What the price checks found per day: prices set aside and warnings about
 * whole series (REQ-DATA-QUAL-15). Days with neither are left out.
 */
@Component({
  selector: 'app-quality-days-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, EmptyState, ErrorState, LoadingState, RefreshNote],
  template: `
    <section class="page-section" aria-labelledby="quality-days-title">
      <div class="section-head">
        <h2 id="quality-days-title">{{ 'Price checks by day' | t }}</h2>
      </div>
      @let rows = shown();
      @if (rows && days.error()) {
        <app-refresh-note [at]="readAt()" (retry)="days.reload()" />
      }
      @if (rows ? null : days.error(); as err) {
        <app-error-state
          [title]="'Could not load the price checks' | t"
          [error]="err"
          (retry)="days.reload()"
        />
      } @else if (!rows) {
        <app-loading-state [label]="'Loading the price checks' | t" [rows]="4" />
      } @else if (rows.length === 0) {
        <app-empty-state
          tone="good"
          [title]="'Nothing found in the last {n} days' | t: { n: lookBack }"
          [message]="'Days when a price check finds something show here, with how often.' | t"
        />
      } @else {
        <app-data-table
          urlKey="checks"
          [caption]="'What the price checks found, newest day first' | t"
          [rows]="rows"
          [columns]="columns"
          [rowKey]="key"
          [pageSize]="10"
          [initialSort]="null"
          filter="off"
          density="compact"
        />
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class QualityDaysPanel {
  private readonly ops = inject(OperationsService);

  protected readonly lookBack = QUALITY_DAYS;
  protected readonly days = resource({ loader: () => this.ops.qualityDays(QUALITY_DAYS) });
  protected readonly shown = keepLoaded(this.days);
  protected readonly readAt = loadedAt(this.days);
  protected readonly auto = autoRefresh(() => [this.days]);

  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.days);
  }

  protected readonly key = (d: QualityDayView) => d.day;
  protected readonly columns: TableColumn<QualityDayView>[] = [
    { key: 'day', label: msg('Day'), format: 'date', mobile: 'title', priority: 1, hoist: 'never' },
    {
      key: 'set_aside',
      label: msg('Prices set aside'),
      format: 'integer',
      mobile: 'figure',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'reasons',
      label: msg('Why set aside'),
      value: (d) => countsText(d.reasons, SET_ASIDE_REASON),
      missing: msg('None'),
      wrap: true,
      hoist: 'never',
    },
    {
      key: 'warnings',
      label: msg('Warnings'),
      format: 'integer',
      mobile: 'inline',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'warning_codes',
      label: msg('What was odd'),
      value: (d) => countsText(d.warning_codes, SERIES_WARNING),
      missing: msg('None'),
      wrap: true,
      hoist: 'never',
    },
  ];
}
