import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';

import { InsightsService } from '../../api/insights.service';
import type { LookThroughView } from '../../api/models';
import { formatDate, formatMoney, formatPercent } from '../../core/format/format';
import { leftOutTexts, otherNotes } from './unpriced';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { LeftOutNote } from '../../shared/ui/figure-notes';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

type LookThrough = LookThroughView['look_through'];
type Dimension = 'names' | 'sector' | 'country';

interface Row {
  key: string;
  label: string;
  value: number;
  weight: number | null | undefined;
  /** "7.0% direct, 2.3% through SPY.US and QQQ.US" */
  detail: string | null;
}

const DIMENSIONS: readonly SegmentOption<Dimension>[] = [
  { value: 'names', label: msg('Single names') },
  { value: 'sector', label: msg('Sector') },
  { value: 'country', label: msg('Country') },
];

const NOT_LISTED = msg('Not in the fund list');

/** Readable labels for the groups the API names in lower case. */
function groupLabel(key: string): string {
  if (key === 'cash') return t('Cash');
  if (key === 'unknown') return t('Unknown');
  if (key === 'not listed') return t(NOT_LISTED);
  return key;
}

function split(direct: number, viaFunds: number, total: number, funds: readonly string[]): string {
  if (!viaFunds) return '';
  const share = (n: number) => (total > 0 ? formatPercent(n / total, { digits: 1 }) : '');
  if (funds.length) {
    const names = funds.join(` ${t('and')} `);
    return direct
      ? t('{direct} direct, {funds} through {names}', {
          direct: share(direct),
          funds: share(viaFunds),
          names,
        })
      : t('All through {names}', { names });
  }
  return direct
    ? t('{direct} direct, {funds} through funds', { direct: share(direct), funds: share(viaFunds) })
    : t('All through funds');
}

/** Rows for one view of the look-through, largest first as the API sends them. */
export function lookThroughRows(
  lt: LookThrough,
  by: Dimension,
  total: number,
  unlisted: readonly string[] = [],
  unmatched: readonly string[] = [],
): Row[] {
  if (by === 'names') {
    const rows: Row[] = lt.names.map((n) => ({
      key: n.key,
      label: n.name ? `${n.name} (${n.key})` : n.key,
      value: n.value,
      weight: n.weight,
      detail: unmatched.includes(n.key)
        ? t('not looked through, no matching ticker')
        : unlisted.includes(n.key)
          ? t('fund, no list')
          : split(n.direct_value, n.fund_value, total, n.funds) || null,
    }));
    // The part of the funds their lists leave out, so the weights add up.
    const rest = lt.fund_value - lt.listed_fund_value;
    if (rest > 0) {
      rows.push({
        key: 'not listed',
        label: t(NOT_LISTED),
        value: rest,
        weight: total > 0 ? rest / total : null,
        detail: null,
      });
    }
    return rows;
  }
  return lt[by].map((s) => ({
    key: s.key,
    label: groupLabel(s.key),
    value: s.value,
    weight: s.weight,
    detail: split(s.direct_value, s.fund_value, total, []) || null,
  }));
}

/**
 * Look-through exposure (roadmap 23.14): each fund you hold split into the
 * companies it owns, so your real weight in a name, a sector or a country
 * shows. Apple counts AAPL plus its share of SPY and QQQ.
 */
@Component({
  selector: 'app-look-through',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, Segmented, LoadingState, ErrorState, EmptyState, LeftOutNote],
  host: { '[class.is-hidden]': 'hidden()' },
  template: `
    <section class="page-section" aria-labelledby="look-title">
      <header class="section-head">
        <h2 id="look-title">{{ 'Inside your funds' | t }}</h2>
        <app-segmented [label]="'Show' | t" [options]="dimensions" [(value)]="dimension" />
      </header>
      <div class="section-body body">
        <p class="hint">
          {{
            'Each fund you hold counts as the companies it owns, by its latest published weights.'
              | t
          }}
        </p>
        @if (data.error(); as err) {
          <app-error-state
            [title]="'Could not look inside your funds' | t"
            [error]="err"
            (retry)="data.reload()"
          />
        } @else if (!data.hasValue()) {
          <app-loading-state [label]="'Loading the look-through' | t" [rows]="4" />
        } @else if (rows().length === 0) {
          <app-empty-state
            [title]="'Nothing to show' | t"
            [message]="'The book holds no priced positions yet.' | t"
          />
        } @else {
          <table class="table rows">
            <caption class="visually-hidden">
              {{
                '{list}, value and weight' | t: { list: listLabel() }
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ listLabel() }}</th>
                <th scope="col" class="end">{{ 'Value' | t }}</th>
                <th scope="col" class="end">{{ 'Weight' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (r of rows(); track r.key) {
                <tr>
                  <th scope="row" class="key">
                    {{ r.label }}
                    @if (r.detail) {
                      <span class="detail">{{ r.detail }}</span>
                    }
                  </th>
                  <td class="num card-money">{{ money(r.value) }}</td>
                  <td class="num weight" [attr.data-label]="'Weight' | t">{{ pct(r.weight) }}</td>
                </tr>
              }
            </tbody>
          </table>
          @for (f of funds(); track f.fund) {
            <p class="hint">
              {{
                '{fund}: {share} of its holdings are listed, as of'
                  | t: { fund: f.fund, share: share(f.covered) }
              }}
              <span class="num">{{ day(f.as_of) }}</span>.
              @if (f.stale) {
                <span class="stale">{{
                  f.age_days === 1
                    ? ('Stale: the list is 1 day old' | t)
                    : ('Stale: the list is {n} days old' | t: { n: f.age_days ?? 0 })
                }}</span>
              }
            </p>
          }
          @for (text of partial(); track text) {
            <app-left-out-note [text]="text" />
          }
          @for (note of notes(); track note) {
            <p class="hint">{{ note }}</p>
          }
        }
      </div>
    </section>
  `,
  styles: `
    @use 'money-cards' as cards;

    .rows {
      @include cards.stack;
    }
    :host {
      display: block;
      min-width: 0;
    }
    :host(.is-hidden) {
      display: none;
    }
    .body {
      display: grid;
      gap: var(--space-3);
    }
    .key {
      font-weight: var(--weight-semibold);
      text-align: left;
      overflow-wrap: anywhere;
    }
    .weight {
      min-width: 6ch;
    }
    .detail {
      display: block;
      color: var(--muted);
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
    }
    .stale {
      color: var(--warn);
      font-weight: var(--weight-semibold);
    }
    .hint {
      max-width: var(--measure);
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class LookThroughPanel {
  private readonly api = inject(InsightsService);
  /** The picked portfolio; the panel waits while it is unknown. */
  readonly portfolio = input<string | null | undefined>(undefined);

  protected readonly dimensions = DIMENSIONS;
  protected readonly dimension = signal<Dimension>('names');
  protected readonly data = resource({
    params: () => (this.portfolio() ? { portfolio: this.portfolio() } : undefined),
    loader: () => this.api.lookThrough(),
  });

  protected readonly rows = computed(() => {
    if (!this.data.hasValue()) return [];
    const v = this.data.value();
    return lookThroughRows(
      v.look_through,
      this.dimension(),
      v.total_value,
      v.funds_without_list ?? [],
      (v.not_looked_through ?? []).map((u) => u.symbol),
    );
  });
  /**
   * Only worth a panel when a held fund has a published list, a holding has
   * no matching ticker (REQ-BOOKS-LT-9), or the load failed. While it loads it
   * holds its place with a skeleton (REQ-BOOKS-ST-1).
   */
  protected readonly hidden = computed(
    () =>
      !this.portfolio() ||
      (this.data.hasValue() &&
        this.funds().length === 0 &&
        !this.data.value().not_looked_through?.length),
  );
  protected readonly funds = computed(() =>
    this.data.hasValue() ? this.data.value().look_through.funds : [],
  );
  protected readonly notes = computed(() =>
    this.data.hasValue() ? otherNotes(this.data.value()) : [],
  );
  /** Holdings left out for want of a price or an exchange rate: how many, and which. */
  protected readonly partial = computed(() =>
    this.data.hasValue() ? leftOutTexts(this.data.value()) : [],
  );
  protected readonly listLabel = computed(() =>
    t(DIMENSIONS.find((d) => d.value === this.dimension())?.label ?? 'Look-through'),
  );

  protected money(value: number): string {
    return formatMoney(value, {
      currency: this.data.hasValue() ? this.data.value().currency : null,
    });
  }
  protected pct(value: number | null | undefined): string {
    return formatPercent(value, { digits: 1 });
  }
  protected share(value: number): string {
    return formatPercent(value, { digits: 0 });
  }
  protected day(value: string): string {
    return formatDate(value);
  }
}
