import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';

import { queryPage } from '../../core/router/url-state';
import { IngestService } from '../../api/ingest.service';
import type { IngestRunView } from '../../api/models';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { keepRows, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { parseInstant } from '../../core/format/format';
import { kindLabel, runStatusLabel, sourceLabel } from './data-labels';
import { EmptyDataHints } from './empty-data';
import { INGEST_KINDS } from './ingest-request';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FirstView } from '../../shared/first-view';

const PAGE_SIZE = 15;
const STATUSES = ['running', 'ok', 'partial', 'error', 'interrupted'] as const;

/**
 * Data update history: what ran, how it ended, counts, the quality summary,
 * a plain error and, for admins, the provider's own error text.
 */
@Component({
  selector: 'app-ingest-runs-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, LoadingState, EmptyState, ErrorState, RefreshNote],
  styleUrls: ['./data-shared.scss'],
  template: `
    <section class="page-section section-flush" aria-labelledby="runs-title">
      <header class="section-head">
        <h2 id="runs-title">
          {{ 'Data updates' | t }}
          @if (page(); as p) {
            <span class="count num"
              >{{ p.total }}
              <span class="visually-hidden">{{
                p.total === 1 ? ('update' | t) : ('updates' | t)
              }}</span></span
            >
          }
        </h2>
      </header>
      <div class="filters">
        <div class="field">
          <label for="runs-status">{{ 'Status' | t }}</label>
          <select
            id="runs-status"
            class="input"
            [value]="status()"
            (change)="status.set($any($event.target).value)"
          >
            <option value="">{{ 'Any status' | t }}</option>
            @for (s of statuses; track s) {
              <option [value]="s">{{ statusLabel(s) }}</option>
            }
          </select>
        </div>
        <div class="field">
          <label for="runs-kind">{{ 'What' | t }}</label>
          <select
            id="runs-kind"
            class="input"
            [value]="kind()"
            (change)="kind.set($any($event.target).value)"
          >
            <option value="">{{ 'Anything' | t }}</option>
            @for (k of kinds; track k.value) {
              <option [value]="k.value">{{ k.label | t }}</option>
            }
          </select>
        </div>
      </div>
      @let p = page();
      @if (p && list.error()) {
        <app-refresh-note [at]="readAt()" (retry)="list.reload()" />
      }
      @if (p ? null : list.error(); as err) {
        <app-error-state
          [title]="'Could not load data updates' | t"
          [error]="err"
          (retry)="list.reload()"
        />
      } @else if (!p) {
        <app-loading-state [label]="'Loading data updates' | t" [rows]="5" />
      } @else if (p.items.length === 0) {
        <app-empty-state
          [title]="'No data updates yet' | t"
          [message]="
            status() || kind() ? ('No updates match these filters.' | t) : (hints.noUpdates() | t)
          "
        />
      } @else {
        <app-data-table
          [caption]="'Data updates, newest first' | t"
          [rows]="p.items"
          [columns]="columns"
          [rowKey]="key"
          [total]="p.total"
          [offset]="p.offset"
          [busy]="list.isLoading()"
          [pageSize]="pageSize"
          (pageChange)="offset.set($event.offset)"
        >
        </app-data-table>
      }
    </section>
  `,
})
export class IngestRunsPanel {
  private readonly ingestApi = inject(IngestService);

  /** Bump to refetch (after an ingest). */
  readonly refresh = input(0);
  /** The newest updates, unfiltered: the page's summary reads them. */
  readonly latest = output<IngestRunView[]>();

  constructor() {
    // The page shows its first view once this is read too.
    inject(FirstView, { optional: true })?.wait(this.list);
    effect(() => {
      const p = this.page();
      if (p && !this.status() && !this.kind() && this.offset() === 0) this.latest.emit(p.items);
    });
  }

  protected readonly hints = inject(EmptyDataHints);
  protected readonly pageSize = PAGE_SIZE;
  protected readonly statuses = STATUSES;
  protected readonly kinds = INGEST_KINDS;
  protected readonly status = signal('');
  protected readonly kind = signal('');
  protected readonly offset = queryPage('updates-page', PAGE_SIZE, () => [
    this.status(),
    this.kind(),
  ]);

  protected readonly list = resource({
    params: () => {
      this.refresh();
      return {
        status: this.status() || undefined,
        kind: this.kind() || undefined,
        limit: PAGE_SIZE,
        offset: this.offset(),
      };
    },
    loader: ({ params }) => this.ingestApi.runs(params),
  });
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly page = keepRows(this.list, () => `${this.status()}|${this.kind()}`);
  protected readonly readAt = loadedAt(this.list);

  /**
   * What ran and how it ended first, then the counts and times. The
   * provider's error text is long, so it sits in the row's detail.
   */
  protected readonly columns: TableColumn<IngestRunView>[] = [
    {
      key: 'kind',
      label: msg('What'),
      value: (r) => kindLabel(r.kind),
      mobile: 'title',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'status',
      label: msg('Status'),
      format: 'status',
      value: (r) => runStatusLabel(r.status),
      status: (r) => ({ word: runStatusLabel(r.status), status: r.status ?? 'unknown' }),
      mobile: 'inline',
      priority: 1,
    },
    {
      key: 'tickers_ok',
      label: msg('Updated'),
      format: 'integer',
      measure: true,
      mobile: 'figure',
    },
    { key: 'tickers_failed', label: msg('Failed'), format: 'integer', measure: true },
    { key: 'started_at', label: msg('Started'), format: 'datetime', mobile: 'inline' },
    {
      key: 'took',
      label: msg('Took'),
      format: 'duration',
      value: (r) => runMs(r),
      duration: (r) => runMs(r),
    },
    { key: 'source', label: msg('Source'), value: (r) => sourceLabel(r.source) },
    {
      key: 'error',
      label: msg('Error'),
      priority: 3,
      group: msg('What went wrong'),
      value: (r) => r.error ?? '',
    },
    {
      // The raw provider error: the API sends it to admins only.
      key: 'error_detail',
      label: msg('Details for admins'),
      priority: 3,
      group: msg('What went wrong'),
      value: (r) => r.error_detail ?? '',
    },
    {
      key: 'bars_checked',
      label: msg('Bars checked'),
      format: 'integer',
      priority: 3,
      group: msg('Quality'),
      value: (r) => r.quality?.bars_checked ?? null,
    },
    {
      key: 'bars_quarantined',
      label: msg('Bars set aside'),
      format: 'integer',
      priority: 3,
      group: msg('Quality'),
      value: (r) => r.quality?.bars_quarantined ?? null,
    },
    {
      key: 'quality_warnings',
      label: msg('Quality warnings'),
      format: 'integer',
      priority: 3,
      group: msg('Quality'),
      value: (r) => warningCount(r),
    },
    {
      key: 'fallback',
      label: msg('Fallback source'),
      priority: 3,
      group: msg('Quality'),
      value: (r) => fallbackSources(r),
    },
    {
      key: 'finished_at',
      label: msg('Finished'),
      format: 'datetime',
      priority: 3,
      group: msg('Times'),
    },
  ];
  protected readonly key = (r: IngestRunView) => String(r.id);
  protected readonly statusLabel = runStatusLabel;

  reload(): void {
    this.list.reload();
  }
}

/** Quality warnings of a bar update; null when it has no quality summary. */
export function warningCount(r: IngestRunView): number | null {
  if (!r.quality) return null;
  return Object.values(r.quality.warnings ?? {}).reduce((sum, n) => sum + n, 0);
}

/** The fallback sources that served some tickers, e.g. "yahoo (2)". */
export function fallbackSources(r: IngestRunView): string {
  const counts = new Map<string, number>();
  for (const source of Object.values(r.quality?.supplied_by ?? {})) {
    counts.set(source, (counts.get(source) ?? 0) + 1);
  }
  return [...counts].map(([source, n]) => `${sourceLabel(source)} (${n})`).join(', ');
}

/** How long a finished update took, in milliseconds; null while it runs. */
export function runMs(r: Pick<IngestRunView, 'started_at' | 'finished_at'>): number | null {
  const start = parseInstant(r.started_at);
  const end = parseInstant(r.finished_at);
  return start && end ? Math.max(0, end.getTime() - start.getTime()) : null;
}
