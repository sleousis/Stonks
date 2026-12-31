import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { JournalService } from '../../api/journal.service';
import type { GroupStatsView } from '../../api/models';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { LeftOutNote, STALE_RATE, StaleNote } from '../../shared/ui/figure-notes';
import type { SegmentOption } from '../../shared/ui/segmented';
import { FirstTrade } from '../../shared/ui/first-trade';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import {
  formatProfitFactor,
  formatR,
  formatRate,
  groupLabel,
  unconvertedText,
} from './journal-format';
import { msg, t } from '../../core/i18n/translate';
import { ratesLine } from '../../shared/returns';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export type ResultsBy = 'plan' | 'tag' | 'mistake' | 'playbook' | 'sleeve' | 'exit_trigger';

const GROUPINGS: readonly SegmentOption<ResultsBy>[] = [
  { value: 'plan', label: msg('Plan') },
  { value: 'tag', label: msg('Tag') },
  { value: 'mistake', label: msg('Mistake') },
  { value: 'playbook', label: msg('Playbook') },
  { value: 'sleeve', label: msg('Strategy') },
  { value: 'exit_trigger', label: msg('Exit') },
];

/** Closed trades grouped by plan, tag, mistake, playbook, strategy or exit. */
@Component({
  selector: 'app-journal-results',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, FirstTrade, ErrorState, LoadingState, LeftOutNote, StaleNote],
  styleUrl: './journal.scss',
  template: `
    <section class="page-section section-flush" aria-labelledby="results-title">
      <header class="section-head">
        <h2 id="results-title">{{ 'Results' | t }}</h2>
      </header>
      <div class="filter-pills group-by" role="group" [attr.aria-label]="'Group results by' | t">
        @for (g of groupings; track g.value) {
          <button
            type="button"
            class="filter-pill"
            [attr.aria-pressed]="g.value === by()"
            (click)="by.set(g.value)"
          >
            {{ g.label | t }}
          </button>
        }
      </div>
      <p class="lead">
        {{ lead | t }}
      </p>

      @if (results.error(); as err) {
        <app-error-state
          [title]="'Could not load your results' | t"
          [error]="err"
          (retry)="results.reload()"
        />
      } @else if (!results.hasValue()) {
        <app-loading-state [label]="'Loading your results' | t" [rows]="4" />
      } @else if (results.value().groups.length === 0 && results.value().unconverted === 0) {
        <app-first-trade [message]="'Results show once a trade closes.' | t" />
      } @else {
        <app-data-table
          urlKey="results"
          [caption]="'Results by {group}' | t: { group: byLabel().toLowerCase() }"
          [rows]="results.value().groups"
          [columns]="columns()"
          [rowKey]="rowKey"
          [initialSort]="{ key: 'trades', dir: 'desc' }"
        />
        @if (results.value().unconverted > 0) {
          <app-left-out-note [text]="leftOut(results.value())" />
        }
        @if (results.value().fx_stale_day; as old) {
          <app-stale-note [day]="old" [text]="staleRate | t" />
        }
        @if (rates(results.value().fx_first_day, results.value().fx_last_day); as line) {
          <p class="lead">{{ line }}</p>
        }
      }
    </section>
  `,
})
export class JournalResults {
  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly groupings = GROUPINGS;
  protected readonly rates = ratesLine;
  protected readonly staleRate = STALE_RATE;
  protected readonly leftOut = unconvertedText;
  protected readonly lead = msg(
    "How your closed trades did, split by what you wrote about them. A trade with two tags counts once under each. Money is in the portfolio's base currency.",
  );
  readonly by = signal<ResultsBy>('plan');

  protected readonly results = resource({
    params: () => ({ by: this.by(), portfolio: this.ctx.selectedId() }),
    loader: ({ params }) => this.journal.breakdown({ by: params.by }),
  });

  protected readonly byLabel = computed(() =>
    t(GROUPINGS.find((g) => g.value === this.by())?.label ?? ''),
  );

  protected readonly columns = computed<TableColumn<GroupStatsView>[]>(() => {
    const by = this.by();
    const base = this.results.hasValue() ? this.results.value().base_currency : null;
    return [
      {
        key: 'key',
        label: this.byLabel(),
        mobile: 'title',
        priority: 1,
        hoist: 'never',
        value: (g) => groupLabel(g.key, by),
      },
      {
        key: 'pnl',
        label: msg('P&L'),
        format: 'signedMoney',
        tone: true,
        mobile: 'figure',
        priority: 1,
        currency: () => base,
      },
      { key: 'trades', label: msg('Closed'), format: 'integer' },
      {
        key: 'win_rate',
        label: msg('Win rate'),
        format: 'number',
        display: (g) => formatRate(g.win_rate),
      },
      {
        // What one more trade like these made on average (REQ-BOOKS-JRN-18).
        key: 'expectancy',
        label: msg('Per trade'),
        format: 'signedMoney',
        tone: true,
        currency: () => base,
      },
      {
        key: 'avg_r',
        label: msg('Average R'),
        format: 'number',
        tone: true,
        display: (g) => formatR(g.avg_r),
      },
      {
        key: 'profit_factor',
        label: msg('Profit factor'),
        format: 'number',
        mobile: 'hide',
        display: (g) => formatProfitFactor(g.profit_factor),
      },
      {
        key: 'largest_win',
        label: msg('Largest win'),
        format: 'signedMoney',
        tone: true,
        priority: 3,
        currency: () => base,
      },
      {
        key: 'largest_loss',
        label: msg('Largest loss'),
        format: 'signedMoney',
        tone: true,
        priority: 3,
        currency: () => base,
      },
    ];
  });

  protected readonly rowKey = (g: GroupStatsView) => g.key;
}
