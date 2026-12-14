import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { StressGridView } from '../../api/models';
import { formatMoney, formatPercent } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** "-10%" or "+5%": a spot move as a whole percent with its sign. */
export function moveLabel(move: number): string {
  return formatPercent(move, { digits: 0, signed: true });
}

/** "+10 pts": a vol shift in vol points. */
export function shiftLabel(shift: number): string {
  const points = Math.round(shift * 100);
  return `${points > 0 ? '+' : ''}${points}`;
}

/**
 * The structure repriced today under spot moves (rows) and vol shifts
 * (columns), as profit against its value now (REQ-ADV-OPTRISK-6). The
 * worst cell is marked. Research only.
 */
@Component({
  selector: 'app-stress-table',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @let g = grid();
    <figure class="stress">
      <figcaption>
        {{ 'If the price and the volatility move today' | t }}
      </figcaption>
      <div
        class="scroll"
        tabindex="0"
        role="region"
        [attr.aria-label]="'If the price and the volatility move today' | t"
      >
        <table>
          <thead>
            <tr>
              <th scope="col">{{ 'Price move' | t }}</th>
              @for (s of g.vol_shifts; track s) {
                <th scope="col" class="num">{{ 'Vol {n} pts' | t: { n: shift(s) } }}</th>
              }
            </tr>
          </thead>
          <tbody>
            @for (r of g.rows; track r.spot_move) {
              <tr>
                <th scope="row" class="num">{{ move(r.spot_move) }}</th>
                @for (p of r.profits; track $index) {
                  <td
                    class="num"
                    [class.gain]="p > 0"
                    [class.loss]="p < 0"
                    [class.worst]="p === g.worst && p < 0"
                  >
                    {{ money(p) }}
                  </td>
                }
              </tr>
            }
          </tbody>
        </table>
      </div>
      <p class="note">{{ 'Worst case on this grid: {v}.' | t: { v: worst() } }}</p>
    </figure>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      max-width: 100%;
    }
    .stress {
      margin: 0;
    }
    figcaption {
      font-weight: 600;
      margin-bottom: 0.5rem;
    }
    .scroll {
      overflow-x: auto;
      max-width: 100%;
    }
    table {
      border-collapse: collapse;
      min-width: 100%;
    }
    th,
    td {
      padding: 0.4rem 0.6rem;
      border-bottom: 1px solid var(--rule);
      white-space: nowrap;
    }
    .num {
      text-align: right;
      font-variant-numeric: tabular-nums;
    }
    .gain {
      color: var(--gain, inherit);
    }
    .loss {
      color: var(--loss, inherit);
    }
    .worst {
      font-weight: 700;
    }
    .note {
      margin: 0.5rem 0 0;
      font-size: var(--text-body);
    }
  `,
})
export class StressTable {
  readonly grid = input.required<StressGridView>();
  readonly currency = input<string | null>(null);

  protected readonly worst = computed(() => this.money(this.grid().worst));

  protected move(m: number): string {
    return moveLabel(m);
  }

  protected shift(s: number): string {
    return shiftLabel(s);
  }

  protected money(v: number): string {
    return formatMoney(v, { currency: this.currency() ?? undefined, signed: true });
  }
}
