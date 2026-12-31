import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { HorizonIcView, SignalIcView } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DataTable, TableCell, type TableColumn } from '../ui/data-table/data-table';
import { StatTile } from '../ui/stat-tile';
import { numOrNa, pctOrNa } from './result-figures';
import { ValueText } from '../ui/value-text';
import { ResearchOnly } from '../ui/research-only';
import { tiedText } from './tied-text';

/** One plain sentence under the table: what IC means. */
export const IC_EXPLANATION = msg(
  'IC shows how well the strategy’s scores ranked the moves that came next across tickers. 0 means no skill, higher is better, and below 0 means it ranked them the wrong way round.',
);

/** Why a signal check could not measure anything, in plain words. */
export function signalIcEmptyText(r: Pick<SignalIcView, 'note' | 'n_tickers'>): string {
  const need = /needs at least (\d+)/.exec(r.note ?? '');
  if (need) {
    return t('Not enough tickers to rank. The check needs at least {need}, this one had {n}.', {
      need: need[1],
      n: r.n_tickers,
    });
  }
  return t('Not enough data to measure the signal. Try more tickers or a longer window.');
}

/**
 * A signal check result: the IC per forward horizon (the decay curve as a
 * table), the average move per score bucket, and how often the scores change.
 *
 *   <app-signal-ic-result [result]="view" />
 */
@Component({
  selector: 'app-signal-ic-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ResearchOnly, ValueText, DataTable, TableCell, StatTile, TranslatePipe],
  template: `
    @let r = result();
    <!-- LAB-UI-4: simulated research, never PAPER or LIVE and never brass. -->
    <app-research-only kind="simulated" />
    @if (r.status !== 'ok') {
      <p class="note" role="status">{{ emptyText() }}</p>
    } @else {
      <div class="summary">
        <app-stat-tile
          [label]="'IC estimate' | t"
          featured
          [help]="false"
          [value]="ic(r.ic_estimate)"
          [detail]="r.ic_horizon ? ('Next {bars}' | t: { bars: bars(r.ic_horizon) }) : null"
        />
        <app-stat-tile [label]="'Tickers' | t" [value]="count(r.n_tickers)" />
        <app-stat-tile
          [label]="'Dates scored' | t"
          [value]="count(r.n_dates)"
          [detail]="'Every {bars}' | t: { bars: bars(r.every_bars) }"
        />
        <app-stat-tile [label]="'Score turnover' | t" [value]="pct(r.score_turnover)" />
      </div>
      <p class="explain">{{ explanation | t }}</p>
      @if (rows().length) {
        <app-data-table
          [caption]="'IC by horizon' | t"
          [rows]="rows()"
          [columns]="columns"
          [rowKey]="rowKey"
          [pageSize]="0"
        >
          <ng-template appCell="horizon" [appCellOf]="rows()" let-h>
            <span class="num">{{ bars(h.horizon) }}</span>
          </ng-template>
          <ng-template appCell="mean_ic" [appCellOf]="rows()" let-h>
            <span class="num" [class.na]="na(h.mean_ic)"><app-value [text]="ic(h.mean_ic)" /></span>
          </ng-template>
          <ng-template appCell="t_stat_hac" [appCellOf]="rows()" let-h>
            <span class="num" [class.na]="na(h.t_stat_hac)"
              ><app-value [text]="num(h.t_stat_hac)"
            /></span>
          </ng-template>
          <ng-template appCell="hit_rate" [appCellOf]="rows()" let-h>
            <span class="num" [class.na]="na(h.hit_rate)"
              ><app-value [text]="pct(h.hit_rate)"
            /></span>
          </ng-template>
          <ng-template appCell="spread_mean" [appCellOf]="rows()" let-h>
            <span class="num" [class.na]="na(h.spread_mean)"
              ><app-value [text]="pct(h.spread_mean, true)"
            /></span>
          </ng-template>
          <ng-template appCell="buckets" [appCellOf]="rows()" let-h>
            <span class="num buckets">{{ buckets(h) }}</span>
          </ng-template>
        </app-data-table>
        <p class="muted foot">
          {{
            'Top minus bottom is the average next move of the highest scored tickers minus the lowest. The buckets run from the lowest scores to the highest. A t-stat above 2 is unlikely to be luck.'
              | t
          }}
        </p>
        @if (tied(); as text) {
          <p class="tied explain">{{ text }}</p>
        }
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .summary {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: repeat(auto-fill, minmax(min(100%, 7.5rem), 1fr));
    }
    .explain,
    .note,
    .foot {
      margin: 0;
    }
    .note {
      padding: var(--space-3) var(--space-4);
      border-radius: var(--r-sheet);
      background: var(--sunk);
    }
    .foot {
      font-size: var(--text-xs);
    }
    .na {
      color: var(--muted);
    }
    .buckets {
      white-space: normal;
    }
  `,
})
export class SignalIcResult {
  readonly result = input.required<SignalIcView>();
  /** Said under the table when names share the buckets. */
  protected readonly tied = computed(() => tiedText(this.result()));

  protected readonly explanation = IC_EXPLANATION;
  /** One plain sentence when the check could not run, never empty tiles. */
  protected readonly emptyText = computed(() => signalIcEmptyText(this.result()));
  protected readonly rows = computed(() =>
    [...(this.result().horizons ?? [])].sort((a, b) => a.horizon - b.horizon),
  );
  protected readonly rowKey = (h: HorizonIcView) => String(h.horizon);
  protected readonly columns: TableColumn<HorizonIcView>[] = [
    { key: 'horizon', label: msg('Next'), mobile: 'title', help: false },
    { key: 'mean_ic', label: msg('Mean IC'), align: 'end' },
    { key: 't_stat_hac', label: 't-stat', align: 'end', help: false },
    { key: 'hit_rate', label: msg('Dates with IC above 0'), align: 'end', help: false },
    { key: 'spread_mean', label: msg('Top minus bottom'), align: 'end', help: false },
    {
      key: 'buckets',
      label: msg('By score bucket'),
      sortable: false,
      mobile: 'hide',
      help: false,
    },
  ];

  /** Not computable: shown as the empty mark in a muted colour. */
  protected na(v: number | null | undefined): boolean {
    return typeof v !== 'number' || !Number.isFinite(v);
  }

  protected ic(v: number | null | undefined): string {
    return numOrNa(v, 3);
  }

  protected num(v: number | null | undefined): string {
    return numOrNa(v, 2);
  }

  protected pct(v: number | null | undefined, signed = false): string {
    return pctOrNa(v, signed);
  }

  protected count(n: number): string {
    return formatNumber(n, { digits: 0 });
  }

  protected bars(n: number): string {
    const count = formatNumber(n, { digits: 0 });
    return n === 1 ? t('{n} bar', { n: count }) : t('{n} bars', { n: count });
  }

  protected buckets(h: HorizonIcView): string {
    return h.quantile_means.map((v) => pctOrNa(v, true)).join(' · ');
  }
}
