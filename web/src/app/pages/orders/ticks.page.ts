import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { queryPage } from '../../core/router/url-state';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { TickRun } from '../../api/models';
import { TicksService } from '../../api/ticks.service';
import { SessionService } from '../../core/auth/session.service';
import { autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { DataTable, TableCell } from '../../shared/ui/data-table/data-table';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { DateTimePipe, DayPipe } from '../../shared/format.pipes';
import { StatusPill } from '../../shared/ui/status-pill';
import { TICK_COLUMNS } from './tick-columns';
import { TickModeTag } from './tick-mode';
import { TickRunner } from './tick-runner';
import { TICK_STATUSES, tickOutcome, tickStatusLabel } from './tick-summary';

const PAGE_SIZE = 25;

export { tickStatusLabel } from './tick-summary';

/**
 * Trading run history (server paged, filter by status) and the runner. Each
 * row says Dry run, or stamps where the orders went, when the run recorded it.
 */
@Component({
  selector: 'app-ticks-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    TranslatePipe,
    RouterLink,
    DateTimePipe,
    DayPipe,
    DataTable,
    TableCell,
    StatusPill,
    TickRunner,
    TickModeTag,
    LoadingState,
    EmptyState,
    ErrorState,
  ],
  template: `
    <div class="page-grid">
      <section class="panel panel-flush span-8 history" aria-labelledby="ticks-title">
        <div class="panel-head">
          <h2 id="ticks-title">{{ 'Trading runs' | t }}</h2>
          @if (canRun()) {
            <!-- Phones list the runs first; the runner sits below them (F121). -->
            <a class="text-link to-runner" href="#run" (click)="toRunner($event)">{{
              'Start a run' | t
            }}</a>
          }
          <div class="head-tools">
            <label class="visually-hidden" for="tick-status">{{ 'Status' | t }}</label>
            <select
              id="tick-status"
              class="input"
              [value]="status()"
              (change)="status.set($any($event.target).value)"
            >
              <option value="">{{ 'Any status' | t }}</option>
              @for (s of statuses; track s.value) {
                <option [value]="s.value" [selected]="s.value === status()">
                  {{ s.label | t }}
                </option>
              }
            </select>
          </div>
        </div>
        @let p = page();
        @if (auto.stale()) {
          <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
        }
        @if (ticks.error(); as err) {
          <app-error-state
            [title]="'Could not load trading runs' | t"
            [error]="err"
            (retry)="ticks.reload()"
          />
        } @else if (!p) {
          <app-loading-state [label]="'Loading trading runs' | t" [rows]="6" />
        } @else if (p.items.length === 0) {
          <app-empty-state
            [title]="status() ? ('No runs with this status' | t) : ('No trading runs yet' | t)"
            [message]="
              status()
                ? ('Pick another status or show all runs.' | t)
                : ('Start a dry run to see what the active strategies would trade.' | t)
            "
          >
            @if (status()) {
              <button type="button" class="btn" (click)="status.set('')">
                {{ 'Show all runs' | t }}
              </button>
            }
          </app-empty-state>
        } @else {
          @for (k of [status()]; track k) {
            <app-data-table
              [caption]="'Trading runs, newest first' | t"
              [rows]="p.items"
              [columns]="columns"
              [rowKey]="key"
              [total]="serverTotal(p)"
              [offset]="p.offset"
              [busy]="ticks.isLoading()"
              [pageSize]="pageSize"
              [initialSort]="{ key: 'started_at', dir: 'desc' }"
              (pageChange)="offset.set($event.offset)"
            >
              <ng-template appCell="as_of" [appCellOf]="p.items" let-t>
                <a
                  class="cell-link"
                  [routerLink]="['/orders/ticks', t.id]"
                  [attr.aria-label]="
                    'Trading run for {day}'
                      | t: { day: t.as_of ? (t.as_of | day) : (t.started_at | dateTime) }
                  "
                  >{{ t.as_of ? (t.as_of | day) : (t.started_at | dateTime) }}</a
                >
              </ng-template>
              <ng-template appCell="status" [appCellOf]="p.items" let-t>
                <app-status-pill [status]="t.status" [label]="statusLabel(t.status)" />
              </ng-template>
              <ng-template appCell="mode" [appCellOf]="p.items" let-t>
                <app-tick-mode [summary]="t.summary" />
              </ng-template>
              <ng-template appCell="outcome" [appCellOf]="p.items" let-t>
                <span
                  [class.muted]="outcome(t).kind === 'none'"
                  [class.loss]="outcome(t).kind === 'error'"
                >
                  {{ outcome(t).text }}
                </span>
              </ng-template>
            </app-data-table>
          }
        }
      </section>

      <app-tick-runner class="span-4 runner" (finished)="ticks.reload()" />
    </div>
  `,
  styleUrl: './orders-views.scss',
  styles: `
    @use 'breakpoints' as bp;

    .head-tools select {
      min-width: 9rem;
    }
    .to-runner {
      display: none;
      margin-left: auto;
    }
    @include bp.phone {
      .to-runner {
        display: inline-flex;
      }
    }
    @include bp.from-desktop {
      .runner {
        align-self: start;
      }
    }
  `,
})
export class TicksPage {
  private readonly ticksApi = inject(TicksService);
  private readonly session = inject(SessionService);
  protected readonly canRun = computed(() => this.session.can('operations.run'));

  protected readonly pageSize = PAGE_SIZE;
  protected readonly statuses = TICK_STATUSES;
  protected readonly status = signal<TickRun['status'] | ''>('');
  protected readonly offset = queryPage('page', PAGE_SIZE, () => this.status());

  protected readonly ticks = keeping(
    resource({
      params: () => ({ status: this.status() || null, limit: PAGE_SIZE, offset: this.offset() }),
      loader: ({ params }) => this.ticksApi.list(params),
    }),
  );
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly page = keepLatest(this.ticks);
  protected readonly auto = autoRefresh(() => [this.ticks]);

  protected readonly columns = TICK_COLUMNS;
  /**
   * Server paging only while the runs fill more than one page: a list that
   * fits on one page is the whole set, so it sorts and shows what is the
   * same for every run once, above the table.
   */
  protected serverTotal(p: { total: number; items: readonly TickRun[] }): number | null {
    return p.total > p.items.length ? p.total : null;
  }
  protected readonly key = (t: TickRun) => t.id;
  protected readonly statusLabel = tickStatusLabel;
  protected readonly outcome = (t: TickRun) => tickOutcome(t.summary);

  /** Jump to the runner below the list, and put focus in it. */
  protected toRunner(event: Event): void {
    event.preventDefault();
    const runner = document.getElementById('run');
    runner?.scrollIntoView({ block: 'start' });
    runner?.querySelector<HTMLElement>('input, button')?.focus({ preventScroll: true });
  }
}
