import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import { OptionsService } from '../../api/options.service';
import { formatDate, formatNumber, formatPercent, formatPrice } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { HelpTip } from '../../shared/ui/help-tip';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { SKEW_BOX, expectedMoveText, skewGeometry, volText } from './options-view';

/**
 * Volatility of one stored chain (REQ-ADV-OPTVIEW-6, -7): IV rank and IV
 * percentile over the stated lookback from the stored history, the at-the-money
 * implied vol of each expiry with the move its straddle prices in, and the
 * skew of the expiry the chain shows. Read from the same day as the chain.
 * Research only.
 */
@Component({
  selector: 'app-vol-term-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, HelpTip, LoadingState, ErrorState, EmptyState],
  template: `
    @if (vol.error(); as err) {
      <app-error-state
        [title]="'Could not load the volatility' | t"
        [error]="err"
        (retry)="vol.reload()"
      />
    } @else if (!vol.hasValue()) {
      <app-loading-state [label]="'Loading the volatility' | t" [rows]="4" />
    } @else if (!vol.value().term.length) {
      <app-empty-state
        compact
        [title]="'No volatility for this day' | t"
        [message]="'The chain has no price for the underlying that day.' | t"
      />
    } @else {
      @let v = vol.value();
      <section class="iv-rank" [attr.aria-label]="'IV rank' | t">
        @if (v.iv_rank; as r) {
          @if (r.rank !== null && r.rank !== undefined) {
            <dl class="rank-figures">
              <div>
                <dt>{{ 'IV rank' | t }} <app-help-tip term="iv_rank" /></dt>
                <dd>{{ whole(r.rank) }}</dd>
              </div>
              <div>
                <dt>{{ 'IV percentile' | t }} <app-help-tip term="iv_percentile" /></dt>
                <dd>{{ whole(r.percentile) }}</dd>
              </div>
            </dl>
            <div class="range" role="img" [attr.aria-label]="rangeLabel()">
              <span class="track"></span>
              <span class="mark" [style.left.%]="clamp(r.rank)"></span>
              <span class="end low">{{ volPct(r.low) }}</span>
              <span class="end high">{{ volPct(r.high) }}</span>
            </div>
          } @else {
            <p class="hint">
              {{
                'IV rank needs {min} days of history. {days} are stored so far.'
                  | t: { min: r.min_days, days: r.days }
              }}
            </p>
          }
          <p class="hint">{{ rankNote() }}</p>
        } @else {
          <p class="hint">{{ 'No IV history is stored for this underlying yet.' | t }}</p>
        }
        @if (v.pricing_note) {
          <p class="hint">
            {{
              'Vols and Greeks here use a flat interest rate: no recent Treasury yields are stored.'
                | t
            }}
          </p>
        }
      </section>
      <div class="halves">
        <div class="term">
          <h3>{{ 'Term structure' | t }} <app-help-tip term="term_structure" /></h3>
          <div
            class="scroll"
            role="region"
            tabindex="0"
            [attr.aria-label]="'Implied volatility and expected move by expiry' | t"
          >
            <table>
              <caption class="visually-hidden">
                {{
                  'Implied volatility and expected move by expiry' | t
                }}
              </caption>
              <thead>
                <tr>
                  <th scope="col">{{ 'Expiry' | t }}</th>
                  <th scope="col" class="num">{{ 'Days' | t }}</th>
                  <th scope="col" class="num">
                    <span class="th-inner">{{ 'ATM IV' | t }} <app-help-tip term="atm_iv" /></span>
                  </th>
                  <th scope="col" class="num">
                    <span class="th-inner"
                      >{{ 'Expected move' | t }} <app-help-tip term="expected_move"
                    /></span>
                  </th>
                </tr>
              </thead>
              <tbody>
                @for (p of v.term; track p.expiry) {
                  <tr [class.picked]="p.expiry === v.skew_expiry">
                    <th scope="row" class="num">{{ day(p.expiry) }}</th>
                    <td class="num">{{ p.days }}</td>
                    <td class="num">{{ volPct(p.atm_iv) }}</td>
                    <td class="num">
                      <span class="move">
                        <span>{{ move(p.expected_move, null, v.currency) }}</span>
                        @if (p.expected_move !== null && p.expected_move_pct !== null) {
                          <span class="pct">{{ movePct(p.expected_move_pct) }}</span>
                        }
                      </span>
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <p class="hint">{{ moveNote() }}</p>
        </div>

        <div class="skew">
          <h3>
            {{ 'Skew on {date}' | t: { date: skewDay() } }}
            <app-help-tip term="skew" />
          </h3>
          @if (skew(); as g) {
            <figure>
              <svg
                [attr.viewBox]="viewBox"
                role="img"
                [attr.aria-label]="skewSummary()"
                preserveAspectRatio="xMidYMid meet"
              >
                @for (tk of g.yTicks; track tk.y) {
                  <line
                    class="grid"
                    [attr.x1]="box.left"
                    [attr.x2]="box.width - box.right"
                    [attr.y1]="tk.y"
                    [attr.y2]="tk.y"
                  />
                  <text class="tick" [attr.x]="box.left - 6" [attr.y]="tk.y + 4" text-anchor="end">
                    {{ tk.label }}
                  </text>
                }
                @for (tk of g.xTicks; track tk.x) {
                  <text class="tick" [attr.x]="tk.x" [attr.y]="box.height - 8" text-anchor="middle">
                    {{ tk.label }}
                  </text>
                }
                @if (g.spotX !== null) {
                  <line
                    class="spot"
                    [attr.x1]="g.spotX"
                    [attr.x2]="g.spotX"
                    [attr.y1]="box.top"
                    [attr.y2]="box.height - box.bottom"
                  />
                }
                <path class="puts" [attr.d]="g.puts" />
                <path class="calls" [attr.d]="g.calls" />
                @for (d of g.dots; track $index) {
                  <circle [class]="d.right" [attr.cx]="d.x" [attr.cy]="d.y" r="3" />
                }
              </svg>
              <figcaption>
                {{ skewCaption | t }}
              </figcaption>
            </figure>
          } @else {
            <p class="hint">{{ 'Too few quotes with a volatility to draw a skew.' | t }}</p>
          }
        </div>
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .iv-rank {
      display: grid;
      gap: var(--space-2);
      margin-bottom: var(--space-6);
      max-width: 40rem;
    }
    .rank-figures {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-8);
      margin: 0;
    }
    .rank-figures dt {
      display: flex;
      align-items: center;
      gap: var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .rank-figures dd {
      margin: var(--space-1) 0 0;
      color: var(--ink);
      font-family: var(--font-mono);
      font-size: var(--text-stat);
      font-variant-numeric: tabular-nums slashed-zero;
    }
    .range {
      position: relative;
      height: 2.25rem;
    }
    .track {
      position: absolute;
      inset: 0.5rem 0 auto;
      height: 2px;
      background: var(--rule);
    }
    .mark {
      position: absolute;
      top: 0.125rem;
      width: 2px;
      height: 0.875rem;
      margin-left: -1px;
      background: var(--chart-line);
    }
    .end {
      position: absolute;
      bottom: 0;
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums slashed-zero;
    }
    .end.low {
      left: 0;
    }
    .end.high {
      right: 0;
    }
    .iv-rank .hint {
      margin: 0;
    }
    .halves {
      display: grid;
      gap: var(--space-6);
      min-width: 0;
      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr);
        gap: var(--space-8);
      }
    }
    .term,
    .skew {
      min-width: 0;
    }
    h3 {
      display: flex;
      align-items: center;
      gap: var(--space-1);
      margin: 0 0 var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .scroll {
      overflow-x: auto;
      max-width: 100%;
    }
    table {
      width: 100%;
      border-collapse: collapse;
    }
    th,
    td {
      padding: var(--space-2) var(--space-2);
      border-bottom: 1px solid var(--rule);
      text-align: left;
      white-space: nowrap;
    }
    thead th {
      white-space: normal;
      vertical-align: bottom;
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
    }
    .th-inner {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
    }
    .num {
      text-align: right;
      font-family: var(--font-mono);
      font-size: var(--mono-scale);
      font-variant-numeric: tabular-nums slashed-zero;
    }
    thead .num {
      font-family: inherit;
      font-size: var(--text-xs);
    }
    tbody th.num {
      text-align: left;
      font-weight: var(--weight-regular);
    }
    .move {
      display: grid;
      justify-items: end;
    }
    .move .pct {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    tr.picked th,
    tr.picked td {
      background: var(--sunk);
      font-weight: var(--weight-medium);
    }
    .hint,
    figcaption {
      margin: var(--space-2) 0 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    figure {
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
    .spot {
      stroke: var(--ink-2);
      stroke-width: 1;
      stroke-dasharray: 4 4;
    }
    .puts,
    .calls {
      fill: none;
      stroke: var(--chart-line);
      stroke-width: 1.75;
      stroke-linejoin: round;
    }
    .puts {
      stroke-dasharray: 6 4;
    }
    circle {
      fill: var(--raise);
      stroke: var(--chart-line);
      stroke-width: 1.5;
    }
  `,
})
export class VolTermCard {
  private readonly api = inject(OptionsService);

  readonly underlying = input.required<string>();
  /** The chain's day ('' for the latest). */
  readonly asOf = input<string>('');
  /** The expiry the chain shows: the skew's expiry. */
  readonly expiry = input<string | null>(null);

  protected readonly box = SKEW_BOX;
  protected readonly skewCaption = msg(
    "Implied volatility by strike. Puts below the price are dashed, calls above it solid. The upright dashed line is today's price.",
  );
  protected readonly viewBox = `0 0 ${SKEW_BOX.width} ${SKEW_BOX.height}`;
  protected readonly vol = resource({
    params: () => ({ underlying: this.underlying(), asOf: this.asOf(), expiry: this.expiry() }),
    loader: ({ params }) => this.api.volatility(params.underlying, params.asOf, params.expiry),
  });

  protected readonly skew = computed(() =>
    this.vol.hasValue() ? skewGeometry(this.vol.value().skew, this.vol.value().spot) : null,
  );
  protected readonly skewDay = computed(() => {
    const e = this.vol.hasValue() ? this.vol.value().skew_expiry : null;
    return e ? formatDate(e) : '';
  });
  protected readonly skewSummary = computed(() => {
    if (!this.vol.hasValue()) return '';
    const pts = this.vol.value().skew;
    if (pts.length < 2) return '';
    const low = pts[0];
    const high = pts[pts.length - 1];
    return t(
      'Skew for {date}: implied volatility {low} at strike {lowStrike} and {high} at strike {highStrike}.',
      {
        date: this.skewDay(),
        low: volText(low.iv),
        lowStrike: formatPrice(low.strike, this.vol.value().currency),
        high: volText(high.iv),
        highStrike: formatPrice(high.strike, this.vol.value().currency),
      },
    );
  });
  protected readonly moveNote = computed(() =>
    t(
      'The expected move is the price of the call plus the put at the strike nearest {price}. A rough guide, not a forecast.',
      {
        price: this.vol.hasValue()
          ? formatPrice(this.vol.value().spot, this.vol.value().currency)
          : '',
      },
    ),
  );

  protected readonly rankNote = computed(() => {
    const r = this.vol.hasValue() ? this.vol.value().iv_rank : null;
    if (!r) return '';
    return t(
      'Over the last {lookback} days: {bucket} day at-the-money IV {iv}, low {low}, high {high}, from {days} days of history.',
      {
        lookback: r.lookback_days,
        bucket: r.bucket_days,
        iv: volText(r.iv),
        low: volText(r.low),
        high: volText(r.high),
        days: r.days,
      },
    );
  });
  protected readonly rangeLabel = computed(() => {
    const r = this.vol.hasValue() ? this.vol.value().iv_rank : null;
    if (!r || r.rank === null || r.rank === undefined) return '';
    return t('IV {iv} sits at {rank} of 100 between its low of {low} and high of {high}.', {
      iv: volText(r.iv),
      rank: this.whole(r.rank),
      low: volText(r.low),
      high: volText(r.high),
    });
  });

  protected whole(n: number | null | undefined): string {
    return n === null || n === undefined ? '–' : formatNumber(Math.round(n), { digits: 0 });
  }

  protected clamp(n: number | null | undefined): number {
    return Math.min(100, Math.max(0, n ?? 0));
  }

  protected day(d: string): string {
    return formatDate(d);
  }

  protected volPct(iv: number | null | undefined): string {
    return volText(iv);
  }

  protected movePct(pct: number | null | undefined): string {
    return pct === null || pct === undefined ? '' : `(±${formatPercent(pct, { digits: 1 })})`;
  }

  protected move(
    m: number | null | undefined,
    pct: number | null | undefined,
    currency: string | null | undefined,
  ): string {
    return expectedMoveText(m, pct, currency);
  }
}
