import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { FlowNext, FlowResultView, FlowTrade, TestCheck } from '../../api/models';
import { formatDate, formatNumber, formatPercent, toneClass } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { ChartSeries } from '../chart/chart-engine';
import { TimeSeriesChart } from '../chart/time-series-chart';
import { HelpTip } from '../ui/help-tip';
import { ResearchOnly } from '../ui/research-only';
import { StatTile } from '../ui/stat-tile';
import { NEXT_BUTTONS, NEXT_TEXTS, holdingName, honestLines, verdictText } from './flow-words';
import { TOO_FEW, numOrNa, pctOrNa, rebase } from './result-figures';
import { windowSentences } from './test-check-note';

/** A daily bar's day, whatever the reader's time zone. An intraday time stays a time. */
function barDay(time: string): string {
  return time.slice(11, 16) === '00:00' ? time.slice(0, 10) : time;
}

/** Trades shown before "All trades". */
const FIRST_TRADES = 5;

/**
 * How a rule strategy did, in the one order every screen uses
 * (REQ-FLOW-TEST-8): a verdict sentence, one chart against holding, three
 * figures, the trades, how often it was checked, one next step, and the
 * rest under "More figures".
 *
 * It draws the server's summary and nothing else, so a backtest, a lab run
 * and the quick test show the same thing. The host says which next steps it
 * can do (`actions`) and gets the tapped one from `act`.
 *
 *   <app-flow-result [summary]="r.summary" [actions]="['change_one']" (act)="go($event)">
 *     <p lead>Why nothing traded</p>
 *     <app-figure-grid more ... />
 *   </app-flow-result>
 */
@Component({
  selector: 'app-flow-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [HelpTip, ResearchOnly, StatTile, TimeSeriesChart, TranslatePipe],
  template: `
    @let s = summary();
    <p class="verdict" data-part="verdict">
      {{ verdict() }} <app-help-tip [term]="s.luck ? 'luck_check' : 'too_few_trades'" />
    </p>
    <ng-content select="[lead]" />

    @if (s.equity.length > 1) {
      <app-time-series-chart
        data-part="chart"
        [ariaLabel]="'How it did against holding, all starting at 100' | t"
        [summary]="chartText()"
        [series]="series()"
        [height]="280"
      />
    } @else {
      <p class="muted small" data-part="chart">
        {{ 'No equity curve: the window had fewer than two bars.' | t }}
      </p>
    }

    <div
      class="tiles"
      data-part="figures"
      role="group"
      [attr.aria-label]="'How much, how deep, how often' | t"
    >
      <app-stat-tile
        [label]="'Made' | t"
        [help]="'total_return'"
        [value]="pct(s.made, true)"
        [detail]="beside('made')"
        [detailTone]="tone(s.made)"
      />
      <app-stat-tile
        [label]="'Worst drop' | t"
        [help]="'max_drawdown'"
        [value]="pct(s.worst_drop)"
        [detail]="beside('worst_drop')"
      />
      <app-stat-tile
        [label]="'Finished trades' | t"
        [value]="count(s.n_trades)"
        [detail]="s.n_open ? ('{n} still held' | t: { n: s.n_open }) : null"
      />
    </div>

    <!-- No landmarks here: a page can show two results at once. -->
    <div data-part="trades">
      <h3>{{ 'Trades' | t }}</h3>
      @if (s.trades.length) {
        <ul class="trades">
          @for (x of firstTrades(); track $index) {
            <li>
              <span class="num day">{{ x.day }}</span>
              <span class="what">{{ x.what }}</span>
              <span class="num" [class]="x.tone">{{ x.result }}</span>
              @if (explains()) {
                <button
                  type="button"
                  class="btn btn-compact btn-tertiary why"
                  [attr.aria-label]="x.whyLabel"
                  (click)="why.emit(x.trade)"
                >
                  {{ 'Why did it buy this?' | t }}
                </button>
              }
            </li>
          }
        </ul>
        @if (restTrades().length) {
          <details>
            <summary>
              <span class="disclosure-chev" aria-hidden="true"></span
              >{{ 'More trades ({n})' | t: { n: restTrades().length } }}
            </summary>
            <ul class="trades">
              @for (x of restTrades(); track $index) {
                <li>
                  <span class="num day">{{ x.day }}</span>
                  <span class="what">{{ x.what }}</span>
                  <span class="num" [class]="x.tone">{{ x.result }}</span>
                  @if (explains()) {
                    <button
                      type="button"
                      class="btn btn-compact btn-tertiary why"
                      [attr.aria-label]="x.whyLabel"
                      (click)="why.emit(x.trade)"
                    >
                      {{ 'Why did it buy this?' | t }}
                    </button>
                  }
                </li>
              }
            </ul>
            @if (s.trades.length < s.n_trades + s.n_open) {
              <p class="muted small">
                {{ 'Only the newest are shown ({n}).' | t: { n: s.trades.length } }}
              </p>
            }
          </details>
        }
      } @else {
        <p class="muted small">{{ 'It made no trade.' | t }}</p>
      }
    </div>

    <div class="honest" data-part="honest">
      @for (line of honest(); track line.help) {
        <p>{{ line.text }} <app-help-tip [term]="line.help" /></p>
      }
      @for (line of windowLines(); track line) {
        <p>{{ line }}</p>
      }
      <!-- LAB-UI-4: simulated research, never PAPER or LIVE and never brass. -->
      <app-research-only kind="hypothetical" />
    </div>

    <div data-part="next">
      @if (ownNext()) {
        <ng-content select="[next-step]" />
      } @else {
        <div class="next callout" role="group" [attr.aria-label]="'Next step' | t">
          <p>
            <strong>{{ nextText().step | t }}</strong> {{ nextText().reason | t }}
          </p>
          @if (canAct()) {
            <button type="button" class="btn" (click)="act.emit(s.next.code)">
              {{ nextButton() | t }}
            </button>
          }
        </div>
      }
    </div>

    <details class="more" data-part="more">
      <summary>
        <span class="disclosure-chev" aria-hidden="true"></span>{{ 'More figures' | t }}
      </summary>
      <div class="more-body">
        <!-- Every figure beside holding for the same days (REQ-FLOW-HONEST-12). -->
        <div class="beside" role="group" [attr.aria-label]="'Beside holding' | t">
          @for (row of table(); track row.label) {
            <dl>
              <dt>{{ row.label | t }} <app-help-tip [term]="row.help" /></dt>
              @for (cell of row.cells; track cell.name) {
                <dd>
                  @if (cell.name) {
                    <span class="who">{{ cell.name }}</span>
                  }
                  <span [class.num]="cell.number">{{ cell.value }}</span>
                </dd>
              }
            </dl>
          }
        </div>
        @if (luckText(); as text) {
          <p class="small">{{ text }} <app-help-tip term="luck_check" /></p>
        }
        <p class="muted small">
          {{ 'Holding is shown without trading costs, which favours it a little.' | t }}
        </p>
        <ng-content select="[more]" />
      </div>
    </details>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    p {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .verdict {
      max-width: var(--measure);
      color: var(--ink);
      font-size: var(--text-lead);
      font-weight: var(--weight-bold);
    }
    .small,
    .honest {
      font-size: var(--text-sm);
    }
    .tiles {
      display: grid;
      gap: var(--space-3);
      grid-template-columns: minmax(0, 1fr);
      @include bp.from-tablet {
        grid-template-columns: repeat(3, minmax(0, 1fr));
      }
      /* One column on a phone: the tile's strip padding (made for two
         columns) would indent every other figure and double the gaps. */
      @include bp.phone {
        gap: var(--space-4);
        > app-stat-tile {
          padding: 0;
        }
      }
    }
    h3 {
      margin-bottom: var(--space-2);
      font-size: var(--text-md);
    }
    .trades {
      margin: 0;
      padding: 0;
      list-style: none;
      border-top: 2px solid var(--rule-strong);
    }
    .trades li {
      display: grid;
      grid-template-columns: 6.5rem minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-2);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-sm);
    }
    .what {
      overflow-wrap: anywhere;
    }
    /* Under the trade it explains, so the figures keep their column. */
    .why {
      grid-column: 2 / -1;
      justify-self: start;
      min-height: var(--touch-min);
    }
    .day {
      color: var(--ink-2);
    }
    .gain {
      color: var(--up);
    }
    .loss {
      color: var(--down);
    }
    /* Each line ends in a help button. The gap keeps those buttons apart
       (WCAG 2.2 target size): 24px boxes on a pointer, and 44px boxes on a
       phone, which a line pitch of at least 34px leaves 24px of. */
    .honest {
      display: grid;
      gap: var(--space-2);
      max-width: var(--measure);
      color: var(--ink-2);
    }
    @media (pointer: coarse), (max-width: 767.98px) {
      .honest {
        gap: var(--space-3);
      }
      .honest p {
        min-height: 24px;
      }
    }
    .next {
      display: grid;
      gap: var(--space-3);
      justify-items: start;
    }
    summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      cursor: pointer;
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .more-body {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .beside {
      display: grid;
      border-top: 2px solid var(--rule-strong);
    }
    dl {
      display: grid;
      gap: var(--space-1) var(--space-3);
      margin: 0;
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-sm);
      @include bp.from-tablet {
        grid-template-columns: repeat(4, minmax(0, 1fr));
      }
    }
    dt {
      font-weight: var(--weight-semibold);
    }
    dd {
      display: flex;
      justify-content: space-between;
      gap: var(--space-2);
      margin: 0;
      @include bp.from-tablet {
        display: grid;
        justify-content: start;
      }
    }
    .who {
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
  `,
})
export class FlowResult {
  readonly summary = input.required<FlowResultView>();
  /** The cut window and changed data of this result. */
  readonly checks = input<TestCheck | null | undefined>(null);
  /** The next steps the page has a button for. */
  readonly actions = input<readonly FlowNext['code'][]>([]);
  /** The page projects its own next step (`next-step`), so this one stays out. */
  readonly ownNext = input(false);
  readonly act = output<FlowNext['code']>();
  /** Each trade offers "Why did it buy this?" (REQ-FLOW-TRACE-2): the page shows the path. */
  readonly explains = input(false);
  readonly why = output<FlowTrade>();

  protected readonly verdict = computed(() => verdictText(this.summary().verdict));
  protected readonly honest = computed(() => honestLines(this.summary()));
  protected readonly windowLines = computed(() => {
    const c = this.checks();
    return c ? windowSentences(c) : [];
  });
  protected readonly nextText = computed(() => {
    const next = this.summary().next;
    return NEXT_TEXTS[next.code] ?? { step: next.message, reason: next.reason };
  });
  protected readonly nextButton = computed(() => NEXT_BUTTONS[this.summary().next.code]);
  protected readonly canAct = computed(() => this.actions().includes(this.summary().next.code));

  protected readonly series = computed<ChartSeries[]>(() => {
    const s = this.summary();
    const line = (
      id: string,
      label: string,
      look: Pick<ChartSeries, 'color' | 'dashed'>,
      points: FlowResultView['equity'],
    ): ChartSeries => {
      const values = rebase(points);
      const daily = points.every((p) => p.timestamp.slice(11, 16) === '00:00');
      return {
        id,
        label,
        kind: 'line',
        format: 'number',
        ...look,
        points: points.map((p, i) => ({
          time: daily ? p.timestamp.slice(0, 10) : p.timestamp,
          value: values[i],
        })),
      };
    };
    return [
      line('strategy', t('Your strategy'), { color: 'primary' }, s.equity),
      ...s.comparisons.map((c) =>
        line(
          c.kind,
          holdingName(c),
          c.kind === 'names' ? { color: 'ink' } : { color: 'violet', dashed: true },
          c.equity,
        ),
      ),
    ];
  });
  protected readonly chartText = computed(() => {
    const s = this.summary();
    return [
      t('Your strategy made {made}.', { made: pctOrNa(s.made, true) }),
      ...s.comparisons.map((c) => `${holdingName(c)}: ${pctOrNa(c.made, true)}.`),
    ].join(' ');
  });

  protected readonly rows = computed(() =>
    this.summary().trades.map((x) => ({
      day: formatDate(barDay(x.bought)),
      what: x.sold
        ? t('Bought {ticker}, sold {day}', {
            ticker: x.ticker,
            day: formatDate(barDay(x.sold)),
          })
        : t('Bought {ticker}, still held', { ticker: x.ticker }),
      result: pctOrNa(x.return_pct, true),
      tone: toneClass(x.return_pct),
      trade: x,
      // The visible words come first, so the name keeps them (WCAG 2.5.3).
      whyLabel: t('Why did it buy this? {ticker} on {day}', {
        ticker: x.ticker,
        day: formatDate(barDay(x.bought)),
      }),
    })),
  );
  protected readonly firstTrades = computed(() => this.rows().slice(0, FIRST_TRADES));
  protected readonly restTrades = computed(() => this.rows().slice(FIRST_TRADES));

  /** Made, worst drop and the yearly ratios, each beside both ways of holding. */
  protected readonly table = computed(() => {
    const s = this.summary();
    const figure = (
      label: string,
      help: string,
      own: number | null | undefined,
      key: 'made' | 'worst_drop' | 'yearly' | 'sharpe' | 'sortino' | 'calmar',
      text: (v: number | null | undefined) => string,
      judged = true,
    ) => ({
      label,
      help,
      // Unjudged, the words stand once for the figure, not once per line.
      cells: judged
        ? [
            { name: t('Your strategy'), value: text(own), number: true },
            ...s.comparisons.map((c) => ({
              name: holdingName(c),
              value: text(c[key]),
              number: true,
            })),
          ]
        : [{ name: '', value: t(TOO_FEW), number: false }],
    });
    const signed = (v: number | null | undefined) => pctOrNa(v, true);
    const num = (v: number | null | undefined) => numOrNa(v);
    return [
      figure(msg('Made'), 'total_return', s.made, 'made', signed),
      figure(msg('Worst drop'), 'max_drawdown', s.worst_drop, 'worst_drop', (v) => pctOrNa(v)),
      figure(msg('Yearly return'), 'cagr', s.yearly, 'yearly', signed, s.judged),
      figure('Sharpe', 'sharpe', s.sharpe, 'sharpe', num, s.judged),
      figure('Sortino', 'sortino', s.sortino, 'sortino', num, s.judged),
      figure('Calmar', 'calmar', s.calmar, 'calmar', num, s.judged),
    ];
  });

  protected readonly luckText = computed(() => {
    const luck = this.summary().luck;
    return luck
      ? t(
          'Its Sharpe is {own}. The best of {tries} rules with no skill would show about {bar} over as many days.',
          {
            own: formatNumber(luck.sharpe, { digits: 2 }),
            tries: luck.tries,
            bar: formatNumber(luck.luck_sharpe, { digits: 2 }),
          },
        )
      : null;
  });

  protected readonly tone = toneClass;

  /** "Holding the same stocks +30%. Holding SPY.US +25%." under a figure. */
  protected beside(key: 'made' | 'worst_drop'): string {
    return this.summary()
      .comparisons.map(
        (c) =>
          `${holdingName(c)}: ${c[key] == null ? '–' : formatPercent(c[key], { signed: key === 'made' })}`,
      )
      .join('. ');
  }

  protected pct(v: number | null | undefined, signed = false): string {
    return pctOrNa(v, signed);
  }

  protected count(v: number): string {
    return formatNumber(v, { digits: 0 });
  }
}
