import { ChangeDetectionStrategy, Component, inject, input, resource } from '@angular/core';

import { RankingsService } from '../../../api/rankings.service';
import type { FactorView, RankPartView, RankingExplainRequest } from '../../../api/models';
import { formatDate, formatMoney, formatNumber, formatPercent } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { DataTable, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { GRADE } from '../factors/factor-sources';
import { leafName } from './ranking-tree';

/**
 * Why one name has its score (REQ-LEAD-RANK-5): each factor's value, its
 * place among the names, its weight and the points it adds. The points add
 * up to the score.
 */
@Component({
  selector: 'app-score-parts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DataTable, ErrorState, LoadingState, TranslatePipe],
  template: `
    @if (why.error(); as err) {
      <app-error-state
        [title]="'Could not load the parts of this score' | t"
        [error]="err"
        (retry)="why.reload()"
      />
    } @else if (!why.hasValue()) {
      <app-loading-state [label]="'Loading the parts of this score' | t" [rows]="3" />
    } @else {
      @let w = why.value();
      <p class="lead">
        {{ 'The points add up to the score of {score}.' | t: { score: number(w.score, 1) } }}
        @if (w.missing_factors) {
          {{ 'A factor with no value takes the rank you chose for that.' | t }}
        }
      </p>
      <app-data-table
        [caption]="'Parts of the score of {ticker}' | t: { ticker: w.ticker }"
        [rows]="w.parts"
        [columns]="columns"
        [pageSize]="0"
        [hoist]="false"
        [initialSort]="{ key: 'score_part', dir: 'desc' }"
        density="compact"
        filter="off"
      />
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    .lead {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class ScoreParts {
  private readonly rankings = inject(RankingsService);

  /** The version that gave the score: `rks_...@3`. */
  readonly ref = input.required<string>();
  readonly request = input.required<RankingExplainRequest>();
  readonly catalog = input<ReadonlyMap<string, FactorView>>(new Map());

  protected readonly why = resource({
    params: () => ({ ref: this.ref(), body: this.request() }),
    loader: ({ params }) => this.rankings.explain(params.ref, params.body),
  });

  protected readonly number = (v: number | null | undefined, digits: number) =>
    formatNumber(v, { digits });

  protected readonly columns: TableColumn<RankPartView>[] = [
    {
      key: 'factor',
      label: msg('Factor'),
      mobile: 'title',
      help: false,
      wrap: true,
      value: (p) => leafName(p.factor, this.catalog()),
    },
    {
      key: 'value',
      label: msg('Value'),
      align: 'end',
      help: false,
      value: (p) => p.value,
      display: (p) =>
        p.currency
          ? formatMoney(p.value, { currency: p.currency, digits: 0 })
          : formatNumber(p.value, { digits: 4 }),
      missing: msg('No value'),
    },
    {
      key: 'place',
      label: msg('Place'),
      align: 'end',
      help: false,
      value: (p) => p.place,
      display: (p) =>
        t('{place} of {n}', {
          place: formatNumber(p.place, { digits: 0 }),
          n: formatNumber(p.ranked, { digits: 0 }),
        }),
      missing: msg('No value'),
    },
    {
      key: 'share',
      label: msg('Part of the score'),
      align: 'end',
      help: false,
      value: (p) => p.share,
      display: (p) => formatPercent(p.share, { digits: 1 }),
    },
    {
      key: 'score_part',
      label: msg('Points'),
      align: 'end',
      help: false,
      mobile: 'figure',
      value: (p) => p.score_part,
      format: 'number',
      digits: 1,
    },
    {
      key: 'filing_date',
      label: msg('Figures from'),
      help: false,
      value: (p) => p.filing_date,
      display: (p) => {
        const grade = p.grade && GRADE[p.grade] ? `, ${t(GRADE[p.grade])}` : '';
        return `${formatDate(p.filing_date)}${grade}`;
      },
      missing: (p) => (p.statements?.length ? null : msg('Prices')),
    },
  ];
}
