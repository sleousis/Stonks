import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
} from '@angular/core';

import { JobsApiService } from '../../api/jobs-api.service';
import type { BacktestResult, DraftBacktestRow } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { formatDateTime, formatNumber } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { CompareResults } from '../../shared/lab-results/compare-results';
import { pctOrNa } from '../../shared/lab-results/result-figures';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { type DraftBacktest, backtestGroups, backtestNote, backtestSide } from './backtest-compare';
import { BlockNames } from './block-names';

/** How many past backtests the two lists offer. */
const PAGE = 50;

/**
 * Two backtests of one draft side by side (REQ-STRAT-STUDIO-25): the newest
 * against the one before it, until the trader picks others. Every Sharpe
 * ratio carries how often the draft was tried (P2).
 */
@Component({
  selector: 'app-draft-compare',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CompareResults, ErrorState, LoadingState, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="cmp-title">
      <div class="panel-head">
        <h2 id="cmp-title">{{ 'Compare backtests' | t }}</h2>
        @if (history(); as h) {
          <span class="muted">{{ triesText() }}</span>
        }
      </div>
      <div class="panel-body body">
        @if (list.error(); as err) {
          <app-error-state
            [title]="'Could not load the past backtests' | t"
            [error]="err"
            (retry)="list.reload()"
          />
        } @else if (!history()) {
          <app-loading-state [label]="'Loading the past backtests' | t" [rows]="2" />
        } @else if (rows().length < 2) {
          <p class="muted">
            {{
              'Run two backtests of this draft, for example before and after a change, to see them side by side.'
                | t
            }}
          </p>
        } @else {
          <div class="form-grid form-grid-2 wide">
            @for (side of sides; track side.id) {
              <div class="field">
                <label [for]="'cmp-' + side.id">{{ side.label | t }}</label>
                <select
                  class="input"
                  [id]="'cmp-' + side.id"
                  (change)="side.pick.set($any($event.target).value)"
                >
                  @for (r of rows(); track r.job_id) {
                    <option [value]="r.job_id" [selected]="r.job_id === side.pick()">
                      {{ optionText(r) }}
                    </option>
                  }
                </select>
              </div>
            }
          </div>
          @if (pair.error(); as err) {
            <app-error-state
              [title]="'Could not load the two results' | t"
              [error]="err"
              (retry)="pair.reload()"
            />
          } @else if (view(); as v) {
            <app-compare-results [a]="v.a" [b]="v.b" [groups]="v.groups" [note]="v.note" />
            <p class="muted small">
              {{
                'The more versions you try, the more likely the best one is luck. A lab run checks for that.'
                  | t
              }}
            </p>
          } @else {
            <app-loading-state [label]="'Loading the two results' | t" [rows]="6" />
          }
        }
      </div>
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .body {
      display: grid;
      gap: var(--space-4);
    }
    .form-grid.wide {
      max-width: none;
    }
    p {
      margin: 0;
    }
    .small {
      font-size: var(--text-sm);
    }
  `,
})
export class DraftCompare {
  private readonly studio = inject(StudioService);
  private readonly jobs = inject(JobsApiService);
  private readonly names = inject(BlockNames);

  readonly draftId = input.required<string>();
  /** Changes when a backtest finished, so the lists pick it up. */
  readonly refresh = input<unknown>(null);

  protected readonly list = resource({
    params: () => ({ id: this.draftId(), refresh: this.refresh() }),
    loader: ({ params }) => this.studio.backtests(params.id, { limit: PAGE }),
  });
  /** The last lists and results stay on screen while new ones load. */
  protected readonly history = keepLatest(this.list);
  protected readonly rows = computed<DraftBacktestRow[]>(() => this.history()?.items ?? []);

  /** Newest first in the list: A is the one before it, B the newest. */
  private readonly pickA = linkedSignal(() => this.rows()[1]?.job_id ?? '');
  private readonly pickB = linkedSignal(() => this.rows()[0]?.job_id ?? '');
  protected readonly sides = [
    { id: 'a', label: 'A', pick: this.pickA },
    { id: 'b', label: 'B', pick: this.pickB },
  ] as const;

  protected readonly pair = resource({
    params: () => {
      const find = (id: string) => this.rows().find((r) => r.job_id === id);
      const [a, b] = [find(this.pickA()), find(this.pickB())];
      return a && b ? { a, b } : undefined;
    },
    loader: async ({ params }) => {
      const [a, b] = await Promise.all([this.load(params.a), this.load(params.b)]);
      return { a, b };
    },
  });

  private readonly loaded = keepLatest(this.pair);
  protected readonly view = computed(() => {
    const pair = this.loaded();
    const h = this.history();
    if (!pair || !h) return null;
    return {
      a: backtestSide(pair.a),
      b: backtestSide(pair.b),
      groups: backtestGroups(pair.a, pair.b, h.n_tries, this.names.measure()),
      note: backtestNote(pair.a, pair.b),
    };
  });

  protected readonly triesText = computed(() => {
    const n = this.history()?.n_tries ?? 0;
    return n === 1 ? t('Tried once') : t('Tried {n} times', { n: formatNumber(n, { digits: 0 }) });
  });

  protected optionText(r: DraftBacktestRow): string {
    return t('Backtest {n}, {when}, return {total}', {
      n: r.number,
      when: formatDateTime(r.created_at),
      total: pctOrNa(r.final_return, true),
    });
  }

  private async load(row: DraftBacktestRow): Promise<DraftBacktest> {
    const job = await this.jobs.get(row.job_id);
    return { number: row.number, job, result: job.result as BacktestResult };
  }
}
