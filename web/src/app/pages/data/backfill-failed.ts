import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
} from '@angular/core';

import { queryPage } from '../../core/router/url-state';
import { IngestService } from '../../api/ingest.service';
import type { BackfillFailedUnitView, BackfillPhaseView } from '../../api/models';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatAgo, formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BusyButton } from '../../shared/ui/busy-button';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { keepRows, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { shortPhaseTitle } from './backfill-state';

const PAGE_SIZE = 25;

/**
 * The parts of the backfill given up on: how many per phase, each with a
 * Try again button, then every part with its last error (REQ-DATA-BF-12).
 * Admins only, like the routes it reads.
 */
@Component({
  selector: 'app-backfill-failed',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, DataTable, ErrorState, RefreshNote, LoadingState],
  template: `
    <section class="page-section section-flush" aria-labelledby="failed-title">
      <div class="section-head">
        <h2 id="failed-title">
          {{ 'Failed parts' | t }} <span class="count num">{{ num(total()) }}</span>
        </h2>
      </div>
      <p class="muted lead">
        {{
          'These parts were given up on after several attempts. Read the error, then try the phase again.'
            | t
        }}
      </p>
      <ul class="phase-list">
        @for (p of failing(); track p.phase) {
          <li>
            <button
              type="button"
              class="pick"
              [attr.aria-pressed]="phase() === p.phase"
              (click)="show(p.phase)"
            >
              {{ title(p) }}
            </button>
            <span class="num muted">{{ '{n} failed' | t: { n: num(p.failed) } }}</span>
            <button
              type="button"
              class="btn btn-compact"
              [appBusy]="busy()"
              [attr.aria-label]="'Try {phase} again' | t: { phase: title(p) }"
              (click)="retry(p)"
            >
              {{ 'Try again' | t }}
            </button>
          </li>
        }
      </ul>
      @let shown = page();
      @if (shown && list.error()) {
        <app-refresh-note [at]="readAt()" (retry)="list.reload()" />
      }
      @if (shown ? null : list.error(); as err) {
        <app-error-state
          [title]="'Could not load the failed parts' | t"
          [error]="err"
          (retry)="list.reload()"
        />
      } @else if (!shown) {
        <app-loading-state [label]="'Loading the failed parts' | t" [rows]="3" />
      } @else {
        <app-data-table
          [caption]="'Failed parts with their last error, newest first in each phase' | t"
          [rows]="shown.items"
          [columns]="columns"
          [rowKey]="key"
          [total]="shown.total"
          [offset]="shown.offset"
          [busy]="list.isLoading()"
          [pageSize]="pageSize"
          [initialSort]="null"
          density="compact"
          (pageChange)="offset.set($event.offset)"
        />
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    @use 'data-shared';

    :host {
      display: block;
      min-width: 0;
    }
    .page-section {
      margin-top: var(--section-gap);
    }
    .lead {
      max-width: var(--measure);
      margin: var(--space-3) 0 0;
      font-size: var(--text-sm);
    }
    .phase-list {
      display: grid;
      max-inline-size: 40rem;
      margin: var(--space-3) 0 var(--space-4);
      padding: 0;
      list-style: none;
    }
    .phase-list li {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      align-items: center;
      gap: var(--space-2) var(--space-4);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    @include bp.phone {
      .phase-list .pick,
      .phase-list .btn {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class BackfillFailed {
  private readonly api = inject(IngestService);
  private readonly confirm = inject(ConfirmService);

  readonly phases = input.required<readonly BackfillPhaseView[]>();
  /** Failed parts got new attempts: the page reads the status again. */
  readonly retried = output<void>();

  protected readonly pageSize = PAGE_SIZE;
  protected readonly busy = signal(false);
  protected readonly failing = computed(() => this.phases().filter((p) => p.failed > 0));
  protected readonly total = computed(() => this.failing().reduce((n, p) => n + p.failed, 0));

  /** The one phase whose parts are listed, or null for all of them. */
  protected readonly phase = linkedSignal<string[], string | null>({
    source: () => this.failing().map((p) => p.phase),
    computation: (ids, before) => ids.find((id) => id === before?.value) ?? null,
  });
  protected readonly offset = queryPage('failed-page', PAGE_SIZE, this.phase);

  protected readonly list = resource({
    // The count is in the key, so a new failure or a retry reads the list again.
    params: () => ({ phase: this.phase(), offset: this.offset(), total: this.total() }),
    loader: ({ params }) =>
      this.api.failedBackfillUnits({
        phase: params.phase ?? undefined,
        offset: params.offset,
        limit: PAGE_SIZE,
      }),
  });
  protected readonly page = keepRows(this.list, () => this.phase() ?? '');
  protected readonly readAt = loadedAt(this.list);

  protected readonly columns: TableColumn<BackfillFailedUnitView>[] = [
    { key: 'unit', label: msg('Part'), mobile: 'title', priority: 1, hoist: 'never' },
    { key: 'title', label: msg('Phase'), value: (u) => shortPhaseTitle(u.title) },
    {
      key: 'error',
      label: msg('Last error'),
      wrap: true,
      priority: 1,
      hoist: 'never',
      missing: msg('Not recorded'),
    },
    {
      key: 'failed_at',
      label: msg('Failed'),
      display: (u) => formatAgo(u.failed_at),
      hoist: 'never',
    },
    { key: 'attempts', label: msg('Attempts'), format: 'integer', priority: 3 },
    { key: 'exchange', label: msg('Exchange'), priority: 3 },
  ];
  protected readonly key = (u: BackfillFailedUnitView) => `${u.phase}:${u.unit}`;

  protected title(p: BackfillPhaseView): string {
    return shortPhaseTitle(p.title);
  }

  protected num(n: number): string {
    return formatNumber(n, { digits: 0 });
  }

  /** List one phase, or every phase when it was the one shown. */
  protected show(phase: string): void {
    this.phase.update((now) => (now === phase ? null : phase));
  }

  protected async retry(p: BackfillPhaseView): Promise<void> {
    if (this.busy()) return;
    const reason = await this.confirm.confirmWithReason({
      title: t('Try {phase} again?', { phase: this.title(p) }),
      message:
        p.failed === 1
          ? t(
              '1 failed part gets new attempts. A running backfill gets to it by itself, otherwise it waits for the next run.',
            )
          : t(
              '{n} failed parts get new attempts. A running backfill gets to them by itself, otherwise they wait for the next run.',
              { n: this.num(p.failed) },
            ),
      confirmLabel: t('Try again'),
    });
    if (reason === null) return;
    this.busy.set(true);
    try {
      await this.api.retryBackfill(reason, [p.phase]);
      this.retried.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
