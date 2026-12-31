import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { InsightsService } from '../../api/insights.service';
import type { HoldingChangeView, ValueChangeView, ValuePartsView } from '../../api/models';
import { formatDate, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { keeping } from '../../shared/keep-resource';

type Period = ValueChangeView['period'];
/** The causes that make a gain or a loss. Deposits are not one of them. */
type Cause = Exclude<keyof ValuePartsView, 'deposits' | 'total' | 'currency'>;

const PERIODS: readonly SegmentOption<Period>[] = [
  { value: '1d', label: msg('1D') },
  { value: '1w', label: msg('1W') },
  { value: '1m', label: msg('1M') },
  { value: 'ytd', label: msg('YTD') },
  { value: '1y', label: msg('1Y') },
  { value: 'inception', label: msg('All') },
];

/** Less than half a cent reads as nothing. */
const NOTHING = 0.005;
const some = (value: number): boolean => Math.abs(value) >= NOTHING;

const CAUSES: readonly { key: Cause; label: string; hint: string }[] = [
  {
    key: 'price',
    label: msg('Price moves'),
    hint: msg('Of the shares you held at the start.'),
  },
  {
    key: 'trades',
    label: msg('New trades'),
    hint: msg('What the shares bought or sold short since then have made.'),
  },
  {
    key: 'exchange_rates',
    label: msg('Exchange rates'),
    hint: msg('On holdings in another currency.'),
  },
  { key: 'dividends', label: msg('Dividends'), hint: msg('After tax withheld.') },
  { key: 'costs', label: msg('Costs'), hint: '' },
  {
    key: 'cash',
    label: msg('Interest and other cash'),
    hint: msg('Interest, and cash entries that are no trade.'),
  },
  { key: 'unexplained', label: msg('Left over'), hint: '' },
];

/** One line of the statement, with where its bar sits on the running total. */
export interface CauseLine {
  key: Cause;
  label: string;
  hint: string;
  value: number;
  /** Percent of the track. */
  left: number;
  width: number;
}

/**
 * The lines from the start to the gain. Each bar starts where the one above
 * ended, so the eye follows how the gain came about.
 */
export function causeLines(
  parts: ValuePartsView,
  hints: Partial<Record<Cause, string>>,
): CauseLine[] {
  let level = 0;
  const steps = CAUSES.map((c) => {
    const from = level;
    level += parts[c.key];
    return { ...c, value: parts[c.key], from, to: level };
  });
  const low = Math.min(0, ...steps.map((s) => s.to));
  const range = Math.max(0, ...steps.map((s) => s.to)) - low;
  const span = some(range) ? range : 0;
  return steps.map(({ key, label, hint, value, from, to }) => ({
    key,
    label,
    hint: hints[key] ?? t(hint),
    value,
    left: span ? ((Math.min(from, to) - low) / span) * 100 : 0,
    // a rounding rest of less than half a cent reads $0.00 and draws nothing
    width: span && some(value) ? (Math.abs(value) / span) * 100 : 0,
  }));
}

/** One row per holding, then the account itself. Together they are the gain. */
interface Row {
  key: string;
  name: string;
  account: boolean;
  parts: ValuePartsView;
}

/**
 * Why the portfolio value changed (REQ-PORT-PNL-22): from the value at the
 * start to the value at the end, cause by cause, then the same per holding.
 * Money moved in or out has its own line under the gain, never inside it, and
 * what no entry explains is shown and said in words.
 */
@Component({
  selector: 'app-value-change',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DataTable, Segmented, EmptyState, ErrorState, LoadingState],
  template: `
    <section class="page-section" aria-labelledby="why-title">
      <header class="section-head">
        <h2 id="why-title">{{ 'Why the value changed' | t }}</h2>
        <app-segmented [label]="'Period' | t" [options]="periods" [(value)]="period" />
      </header>
      <div class="section-body" [attr.aria-busy]="change.isLoading()">
        @if (change.error(); as err) {
          <app-error-state
            [title]="'Could not load why the value changed' | t"
            [error]="err"
            (retry)="change.reload()"
          />
        } @else if (view(); as v) {
          @if (v.parts; as parts) {
            <dl class="statement" [class.stale]="change.isLoading()">
              <div class="edge">
                <dt>{{ 'Value on {day}' | t: { day: day(v.start_day) } }}</dt>
                <dd class="num">{{ money(v.start_value) }}</dd>
              </div>
              @for (line of lines(); track line.key) {
                <div class="cause" [attr.data-cause]="line.key">
                  <dt>
                    {{ line.label | t }}
                    <span class="hint">{{ line.hint }}</span>
                  </dt>
                  <dd class="track" aria-hidden="true">
                    <span
                      class="bar"
                      [class.loss]="line.value < 0"
                      [class.left-over]="line.key === 'unexplained'"
                      [style.left.%]="line.left"
                      [style.width.%]="line.width"
                    ></span>
                  </dd>
                  <dd class="num" [class]="line.key === 'unexplained' ? '' : tone(line.value)">
                    {{ signed(line.value) }}
                  </dd>
                </div>
              }
              <div class="sum">
                <dt>{{ 'Gain or loss' | t }}</dt>
                <dd class="num" [class]="tone(v.gain ?? 0)">{{ signed(v.gain) }}</dd>
              </div>
              <div class="moved">
                <dt>
                  {{ 'Deposits and withdrawals' | t }}
                  <span class="hint">{{ 'Money you moved in or out. Never a gain.' | t }}</span>
                </dt>
                <dd class="num">{{ signed(parts.deposits) }}</dd>
              </div>
              <div class="edge">
                <dt>{{ 'Value on {day}' | t: { day: day(v.end_day) } }}</dt>
                <dd class="num">{{ money(v.end_value) }}</dd>
              </div>
            </dl>

            @if (reasons().length) {
              <div class="reasons">
                <h3>{{ 'What is left over' | t }}</h3>
                <ul>
                  @for (reason of reasons(); track reason) {
                    <li>{{ reason }}</li>
                  }
                </ul>
              </div>
            }
            @if (v.currency_not_counted) {
              <p class="hint">
                {{
                  'This paper portfolio counts shares in another currency one for one, so exchange rates do not move its value.'
                    | t
                }}
              </p>
            }

            @if (rows().length) {
              <h3 class="by-holding">{{ 'By holding' | t }}</h3>
              <app-data-table
                urlKey="gains"
                [caption]="'What each holding added to the gain or loss' | t"
                [rows]="rows()"
                [columns]="columns()"
                [rowKey]="rowKey"
                [hoist]="false"
              />
            }
          } @else {
            <app-empty-state
              compact
              [title]="'Not enough history for this period' | t"
              [message]="
                'It takes a saved value at the start and one at the end. Pick a shorter period, or come back after the next trading run.'
                  | t
              "
            />
          }
        } @else {
          <app-loading-state [label]="'Loading why the value changed' | t" [rows]="6" />
        }
      </div>
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;

    .statement {
      margin: 0 0 var(--space-5);
      transition: opacity var(--dur-fast) var(--ease-out);
    }
    .stale {
      opacity: 0.55;
    }
    .statement > div {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: var(--space-2) var(--space-4);
      align-items: center;
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    dt {
      min-width: 0;
      overflow-wrap: anywhere;
    }
    dt .hint {
      display: block;
      color: var(--muted);
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
    }
    dd {
      margin: 0;
    }
    dd.num {
      text-align: right;
      white-space: nowrap;
    }
    .track {
      position: relative;
      grid-column: 1 / -1;
      grid-row: 2;
      height: 6px;
    }
    .bar {
      position: absolute;
      inset-block: 0;
      min-width: 2px;
      border-radius: 2px;
      background: var(--up);
    }
    .bar.loss {
      background: var(--down);
    }
    .bar.left-over {
      background: var(--muted);
    }
    .edge,
    .sum {
      font-weight: var(--weight-semibold);
    }
    .statement > .cause:has(+ .sum) {
      border-bottom-color: var(--rule-strong);
    }
    .statement > .edge:last-child {
      border-bottom: 0;
    }
    .reasons {
      margin-bottom: var(--space-5);
    }
    .reasons ul {
      max-width: 70ch;
      margin: var(--space-2) 0 0;
      padding-left: var(--space-5);
    }
    .reasons li + li {
      margin-top: var(--space-1);
    }
    .by-holding {
      margin: var(--space-5) 0 var(--space-2);
    }
    @include bp.from-tablet {
      .statement > div {
        grid-template-columns: minmax(0, 20rem) minmax(0, 1fr) minmax(8rem, auto);
      }
      .statement > div > dd.num {
        grid-column: 3;
      }
      .track {
        grid-column: 2;
        grid-row: 1;
        height: 10px;
      }
    }
  `,
})
export class ValueChange {
  private readonly api = inject(InsightsService);
  private readonly portfolioCtx = inject(PortfolioContextService);

  /** The picked portfolio, or null while there is none to ask about. */
  readonly portfolio = input.required<string | null>();

  protected readonly periods = PERIODS;
  protected readonly period = signal<Period>('inception');

  readonly change = keeping(
    resource({
      params: () =>
        this.portfolio()
          ? { portfolio: this.portfolioCtx.selectedId(), period: this.period() }
          : undefined,
      loader: ({ params }) => this.api.valueChange(params.period),
    }),
  );

  /** The last answer stays, dimmed, while another period of the same portfolio loads. */
  protected readonly view = linkedSignal<
    { portfolio: string | null; value: ValueChangeView | null },
    ValueChangeView | null
  >({
    source: () => ({
      portfolio: this.portfolio(),
      value: this.change.hasValue() ? this.change.value() : null,
    }),
    computation: (now, before) =>
      now.value ?? (before?.source.portfolio === now.portfolio ? before.value : null),
  });

  protected readonly lines = computed(() => {
    const v = this.view();
    if (!v?.parts) return [];
    return causeLines(v.parts, {
      costs: this.costsHint(v),
      unexplained: this.reasons().length
        ? t('No trade, price or cash entry accounts for it.')
        : t('Nothing. Every change is accounted for.'),
    });
  });

  private costsHint(v: ValueChangeView): string {
    const c = v.costs;
    if (!c || !(some(c.fees) || some(c.slippage) || some(c.other))) return t('None.');
    return t('Fees {fees}, slippage {slippage}, financing and other {other}.', {
      fees: this.inText(c.fees),
      slippage: this.inText(c.slippage),
      other: this.inText(c.other),
    });
  }

  /** What is left over, in words, with each place it was found. */
  protected readonly reasons = computed(() => {
    const v = this.view();
    const left = v?.unexplained;
    if (!v || !left) return [];
    const said: string[] = [];
    if (some(left.shares))
      said.push(
        t(
          '{amount}: shares came or went with no trade or split recorded for them. A transfer between brokers looks like this.',
          { amount: this.inText(left.shares) },
        ),
      );
    if (some(left.cash))
      said.push(
        t(
          "{amount}: cash moved with no entry behind it. A deposit, a fee or a dividend may be missing from your broker's records.",
          { amount: this.inText(left.cash) },
        ),
      );
    if (some(left.prices))
      said.push(
        t(
          '{amount}: the saved values do not match the prices known now. A price was corrected later or is missing, or a split was recorded late.',
          { amount: this.inText(left.prices) },
        ),
      );
    if (v.unpriced?.length)
      said.push(
        t('No price or exchange rate for {names}, so what they did is in here.', {
          names: v.unpriced.join(', '),
        }),
      );
    if (v.unconfirmed)
      said.push(
        t(
          'Cash went up by {amount}, not confirmed as a deposit. It is in here, so there is no gain or loss to show.',
          { amount: this.inText(v.unconfirmed) },
        ),
      );
    else if (v.gain === null)
      said.push(
        t(
          'Money you moved in or out could not be converted. It is in here, so there is no gain or loss to show.',
        ),
      );
    if (v.fx_missing?.length)
      said.push(
        t('No exchange rate from {currencies} to {base}.', {
          currencies: v.fx_missing.join(', '),
          base: v.currency,
        }),
      );
    return said;
  });

  protected readonly rows = computed<Row[]>(() => {
    const v = this.view();
    if (!v) return [];
    const rows: Row[] = (v.holdings ?? []).map((h: HoldingChangeView) => ({
      key: h.symbol,
      name: h.symbol,
      account: false,
      parts: h.parts,
    }));
    if (rows.length && v.account && CAUSES.some((c) => some(v.account![c.key])))
      rows.push({
        key: '#account',
        name: t('Cash, no holding'),
        account: true,
        parts: v.account,
      });
    return rows;
  });

  /** The gain, then each cause that touched at least one row. */
  protected readonly columns = computed<readonly TableColumn<Row>[]>(() => [
    {
      key: 'name',
      label: msg('Holding'),
      mobile: 'title',
      priority: 1,
      hoist: 'never',
    },
    {
      key: 'gain',
      label: msg('Gain or loss'),
      // money moved with no rate sits in the account row, and is no gain
      value: (r) =>
        r.account && this.view()?.gain === null ? null : r.parts.total - r.parts.deposits,
      format: 'signedMoney',
      tone: true,
      mobile: 'figure',
      priority: 1,
      currency: this.currency,
    },
    ...CAUSES.filter((c) => this.rows().some((r) => some(r.parts[c.key]))).map(
      (c): TableColumn<Row> => ({
        key: c.key,
        label: c.label,
        value: (r) => r.parts[c.key],
        format: 'signedMoney',
        currency: this.currency,
        help: false,
        mobile: 'show',
      }),
    ),
  ]);

  protected readonly rowKey = (r: Row) => r.key;
  private readonly currency = () => this.view()?.currency ?? null;
  protected readonly day = (value: string | null) => (value ? formatDate(value) : '');
  protected readonly money = (value: number | null) =>
    formatMoney(value, { currency: this.currency() });
  /** A signed amount, never "-$0.00". */
  protected readonly signed = (value: number | null) =>
    formatMoney(value !== null && !some(value) ? 0 : value, {
      signed: true,
      currency: this.currency(),
    });
  /** The same inside a sentence: the minus never ends a line without its amount. */
  private readonly inText = (value: number) => this.signed(value).replace('-', '-\u2060');
  protected readonly tone = (value: number) => (some(value) ? (value > 0 ? 'gain' : 'loss') : '');
}
