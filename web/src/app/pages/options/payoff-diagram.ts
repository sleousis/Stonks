import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { OptionPayoffView, PayoffLegView } from '../../api/models';
import { formatDate, formatMoney } from '../../core/format/format';
import {
  PAYOFF_BOX,
  boundText,
  costText,
  legText,
  payoffGeometry,
  structureLabel,
} from './options-view';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { HelpTip } from '../../shared/ui/help-tip';

/**
 * A structure's profit at expiry against the underlying's price: the
 * line, gain and loss shaded either side of zero, today's price marked,
 * with its legs and the deciding figures beside it. The value today and on
 * a chosen date before expiry (REQ-ADV-OPTVIEW-5) draw as their own lines,
 * told apart by dash as well as colour and named in a legend. Drawn in SVG,
 * and summed up in words for screen readers.
 */
@Component({
  selector: 'app-payoff-diagram',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, HelpTip],
  template: `
    @let p = payoff();
    <div class="figures">
      <div class="figure">
        <span class="label">{{ 'Cost to open' | t }} <app-help-tip term="cost_to_open" /></span>
        <span class="value">{{ cost() }}</span>
      </div>
      <div class="figure">
        <span class="label">{{ 'Max loss' | t }} <app-help-tip term="max_loss" /></span>
        <span class="value loss">{{ maxLoss() }}</span>
      </div>
      <div class="figure">
        <span class="label">{{ 'Max gain' | t }} <app-help-tip term="max_gain" /></span>
        <span class="value gain">{{ maxGain() }}</span>
      </div>
      <div class="figure">
        <span class="label">{{ 'Breakeven' | t }} <app-help-tip term="option_breakeven" /></span>
        <span class="value">{{ breakevens() }}</span>
      </div>
    </div>

    @if (geometry(); as g) {
      <figure class="chart">
        <svg
          [attr.viewBox]="viewBox"
          role="img"
          [attr.aria-label]="summary()"
          preserveAspectRatio="xMidYMid meet"
        >
          @for (t of g.yTicks; track t.y) {
            <line
              class="grid"
              [attr.x1]="box.left"
              [attr.x2]="box.width - box.right"
              [attr.y1]="t.y"
              [attr.y2]="t.y"
            />
            <text class="tick" [attr.x]="box.left - 6" [attr.y]="t.y + 4" text-anchor="end">
              {{ t.label }}
            </text>
          }
          @for (t of g.xTicks; track t.x) {
            <text class="tick" [attr.x]="t.x" [attr.y]="box.height - 8" text-anchor="middle">
              {{ t.label }}
            </text>
          }
          <path class="area-gain" [attr.d]="g.gain" />
          <path class="area-loss" [attr.d]="g.loss" />
          <line
            class="zero"
            [attr.x1]="box.left"
            [attr.x2]="box.width - box.right"
            [attr.y1]="g.zeroY"
            [attr.y2]="g.zeroY"
          />
          @if (g.spotX !== null) {
            <line
              class="spot"
              [attr.x1]="g.spotX"
              [attr.x2]="g.spotX"
              [attr.y1]="box.top"
              [attr.y2]="box.height - box.bottom"
            />
          }
          @if (p.today?.length) {
            <path class="line-today" [attr.d]="g.others[0]" />
          }
          @if (p.dated?.length) {
            <path class="line-dated" [attr.d]="g.others[p.today?.length ? 1 : 0]" />
          }
          <path class="line" [attr.d]="g.line" />
        </svg>
        <figcaption>
          {{ caption | t: { underlying: p.underlying, spot: spot() } }}
        </figcaption>
        @if (p.today?.length || p.dated?.length) {
          <ul class="legend" [attr.aria-label]="'Lines on the chart' | t">
            <li><span class="swatch expiry" aria-hidden="true"></span>{{ 'At expiry' | t }}</li>
            @if (p.today?.length) {
              <li>
                <span class="swatch today" aria-hidden="true"></span>{{ 'Today' | t }}
                <app-help-tip term="value_before_expiry" />
              </li>
            }
            @if (p.dated?.length && p.value_date) {
              <li>
                <span class="swatch dated" aria-hidden="true"></span
                >{{ 'On {date}' | t: { date: valueDay() } }}
              </li>
            }
          </ul>
          @if (todaySummary(); as s) {
            <p class="visually-hidden">{{ s }}</p>
          }
        } @else {
          <p class="hint">{{ noModelLine | t }}</p>
        }
      </figure>
    }

    <div class="legs">
      <h3>{{ 'Legs, picked from the chain of {date}' | t: { date: day() } }}</h3>
      <ul>
        @for (leg of p.legs; track leg.instrument) {
          <li>
            <span>{{ legLine(leg) }}</span>
            <span class="price">{{ 'at {price}' | t: { price: price(leg.price) } }}</span>
          </li>
        }
      </ul>
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    /* The four figures: a summary strip, 1px rules between cells. */
    .figures {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      border-top: 1px solid var(--rule);
      border-bottom: 1px solid var(--rule);
      overflow: hidden;
      @include bp.from-tablet {
        grid-template-columns: repeat(4, minmax(0, 1fr));
      }
    }
    .figure {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
      margin: -1px 0 0 -1px;
      padding: var(--space-3) var(--space-4);
      border-top: 1px solid var(--rule);
      border-left: 1px solid var(--rule);
    }
    .label {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .value {
      font-family: var(--font-mono);
      font-size: var(--text-stat);
      letter-spacing: -0.03em;
      font-variant-numeric: tabular-nums slashed-zero;
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
    @include bp.phone {
      .value {
        font-size: var(--text-md);
      }
    }
    .gain {
      color: var(--up);
    }
    .loss {
      color: var(--down);
    }
    .chart {
      margin: 0;
      min-width: 0;
    }
    svg {
      display: block;
      width: 100%;
      height: auto;
    }
    .grid {
      stroke: var(--chart-grid);
      stroke-width: 1;
      stroke-dasharray: 2 3;
    }
    .tick {
      fill: var(--chart-text);
      font-size: var(--text-xs);
      font-family: var(--font-mono);
    }
    .zero {
      stroke: var(--muted);
      stroke-width: 1;
    }
    .spot {
      stroke: var(--ink-2);
      stroke-width: 1;
      stroke-dasharray: 4 4;
    }
    .line {
      fill: none;
      stroke: var(--chart-line);
      stroke-width: 1.75;
      stroke-linejoin: round;
    }
    .line-today,
    .line-dated {
      fill: none;
      stroke: var(--chart-violet);
      stroke-width: 1.5;
      stroke-linejoin: round;
    }
    .line-dated {
      stroke-dasharray: 6 4;
    }
    .legend {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-5);
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .legend li {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      padding: 0;
      border: 0;
      font-family: inherit;
      font-size: inherit;
    }
    .swatch {
      display: inline-block;
      width: 20px;
      height: 0;
      border-top: 2px solid var(--chart-line);
    }
    .swatch.today {
      border-top-color: var(--chart-violet);
    }
    .swatch.dated {
      border-top: 2px dashed var(--chart-violet);
    }
    .hint {
      margin: var(--space-2) 0 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .area-gain {
      fill: var(--up-soft);
    }
    .area-loss {
      fill: var(--down-soft);
    }
    figcaption {
      margin-top: var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    h3 {
      margin: 0 0 var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    ul {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: flex;
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-2);
      font-family: var(--font-mono);
      font-size: var(--mono-scale);
    }
    .price {
      color: var(--ink-2);
    }
  `,
})
export class PayoffDiagram {
  readonly payoff = input.required<OptionPayoffView>();

  protected readonly box = PAYOFF_BOX;
  protected readonly viewBox = `0 0 ${PAYOFF_BOX.width} ${PAYOFF_BOX.height}`;
  protected readonly legLine = (leg: PayoffLegView) => legText(leg, this.payoff().currency);
  protected readonly caption = msg(
    "Profit at expiry by the price of {underlying}. The dashed line is today's price, {spot}.",
  );

  protected readonly noModelLine = msg(
    'Only the expiry line shows: a leg has no implied volatility to price it before then.',
  );

  protected readonly geometry = computed(() => {
    const p = this.payoff();
    const others = [p.today, p.dated].filter(
      (line): line is NonNullable<typeof line> => !!line?.length,
    );
    return payoffGeometry(p.points, p.spot, p.currency, undefined, others);
  });
  protected readonly valueDay = computed(() => {
    const d = this.payoff().value_date;
    return d ? formatDate(d) : '';
  });
  /** The value today at today's price, said once for screen readers. */
  protected readonly todaySummary = computed(() => {
    const p = this.payoff();
    if (!p.today?.length) return null;
    const near = p.today.reduce((a, b) =>
      Math.abs(b.spot - p.spot) < Math.abs(a.spot - p.spot) ? b : a,
    );
    return t('Profit today at the current price: {profit}.', {
      profit: formatMoney(near.profit, { currency: p.currency, signed: true }),
    });
  });
  protected readonly cost = computed(() => costText(this.payoff().cost, this.payoff().currency));
  protected readonly maxLoss = computed(() =>
    boundText(this.payoff().max_loss, this.payoff().currency),
  );
  protected readonly maxGain = computed(() =>
    boundText(this.payoff().max_gain, this.payoff().currency),
  );
  protected readonly breakevens = computed(() => {
    const b = this.payoff().breakevens;
    return b.length ? b.map((x) => this.price(x)).join(` ${t('and')} `) : t('None');
  });
  protected readonly spot = computed(() => this.price(this.payoff().spot));
  protected readonly day = computed(() => formatDate(this.payoff().as_of));
  protected readonly summary = computed(() => {
    const p = this.payoff();
    return t(
      '{structure} on {underlying}: {cost}, max loss {loss}, max gain {gain}, breakeven {breakeven}.',
      {
        structure: structureLabel(p.structure),
        underlying: p.underlying,
        cost: this.cost(),
        loss: this.maxLoss(),
        gain: this.maxGain(),
        breakeven: this.breakevens(),
      },
    );
  });

  protected price(value: number): string {
    return formatMoney(value, { currency: this.payoff().currency });
  }
}
