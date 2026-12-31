import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { GapMonthView, GapPartView } from '../../api/models';
import { formatPercent, wordsLocale } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { StatusPill } from '../../shared/ui/status-pill';

/** Each cause of a gap in console words (REQ-LEAD-GAP-10). */
export const PART_WORDS: Record<GapPartView['part'], string> = {
  costs: msg('Commissions and taxes'),
  price: msg('A better or worse price'),
  currency: msg('Changing currency'),
  blocked_or_rounded: msg('Orders a rule blocked or rounded'),
  not_filled: msg('Orders not filled'),
  halts_and_people: msg('Halts and changes by hand'),
  revised_data: msg('Prices corrected later'),
  unexplained: msg('No known cause'),
};

/** Smaller than this reads as 0.00% and is left out. */
const SEEN_BPS = 0.5;

export interface GapBar extends GapPartView {
  words: string;
  value: string;
  /** Where its bar starts and how long it is, in percent of the track. */
  left: number;
  width: number;
}

function percent(bps: number): string {
  return formatPercent(bps / 10_000, { signed: true });
}

/**
 * The parts of a month worth showing, each as a bar from the middle: left
 * cost the real result, right helped it. The unexplained part always shows,
 * since its size is what the month is judged by.
 */
export function gapBars(month: GapMonthView): GapBar[] {
  const seen = month.parts.filter((p) => p.part === 'unexplained' || Math.abs(p.bps) >= SEEN_BPS);
  const most = Math.max(...seen.map((p) => Math.abs(p.bps)), 1);
  return seen.map((p) => {
    const width = (Math.abs(p.bps) / most) * 50;
    return {
      ...p,
      words: PART_WORDS[p.part],
      value: percent(p.bps),
      left: p.bps < 0 ? 50 - width : 50,
      width,
    };
  });
}

/** "2027-03" as "March 2027" in the console language. */
export function monthName(month: string): string {
  return new Intl.DateTimeFormat(wordsLocale(), {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(`${month}-01T00:00:00Z`));
}

/**
 * Why a real result differs from its replayed test, month by month
 * (REQ-LEAD-GAP-10): the gap, each cause with its share, and whether the
 * month is explained. Percentages of the portfolio's value, never money.
 */
@Component({
  selector: 'app-gap-months',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, TranslatePipe],
  template: `
    <h3 id="record-why-title">{{ 'Why it differs from its test' | t }}</h3>
    <p class="muted">
      {{
        'Each month splits the difference by cause, in percent of your portfolio. A month where too much has no known cause says Not explained.'
          | t
      }}
    </p>
    <div class="months">
      @for (m of rows(); track m.month; let first = $first) {
        <details [open]="first" [attr.data-month]="m.month">
          <summary>
            <span class="month">{{ m.name }}</span>
            <span class="num gap">{{ m.gap }}</span>
            <app-status-pill
              [status]="m.explained ? 'pass' : 'warn'"
              [tone]="m.explained ? 'neutral' : 'warn'"
              [label]="(m.explained ? 'Explained' : 'Not explained') | t"
            />
          </summary>
          <ul class="parts" [attr.aria-label]="'Causes in {month}' | t: { month: m.name }">
            @for (p of m.bars; track p.part) {
              <li [attr.data-part]="p.part">
                <span class="words">{{ p.words | t }}</span>
                <span class="track" aria-hidden="true">
                  <span class="bar" [style.left.%]="p.left" [style.width.%]="p.width"></span>
                </span>
                <span class="num value">{{ p.value }}</span>
              </li>
            }
          </ul>
          @if (!m.explained) {
            <p class="muted small">
              {{
                'Up to {limit} may stay without a cause in this month. You get one alert when it grows, and trading goes on.'
                  | t: { limit: m.limit }
              }}
            </p>
          }
        </details>
      }
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      margin-top: var(--space-4);
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule-strong);
    }
    h3 {
      margin: 0;
      font-size: var(--text-md);
    }
    p {
      max-width: var(--measure);
      margin: 0;
    }
    .small {
      font-size: var(--text-sm);
    }
    details {
      border-bottom: 1px solid var(--rule);
    }
    summary {
      display: grid;
      grid-template-columns: 12px minmax(0, 1fr) auto minmax(7.5rem, auto);
      align-items: center;
      gap: var(--space-3);
      min-height: var(--touch-min);
      padding-block: var(--space-1);
      list-style: none;
      cursor: pointer;
    }
    summary::-webkit-details-marker {
      display: none;
    }
    summary::before {
      content: '';
      width: 7px;
      height: 7px;
      border-right: 2px solid var(--ink-2);
      border-bottom: 2px solid var(--ink-2);
      transform: rotate(-45deg);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    details[open] > summary::before {
      transform: rotate(45deg);
    }
    .month {
      color: var(--ink);
      font-weight: var(--weight-label);
    }
    .parts {
      display: grid;
      margin: 0;
      padding: 0 0 var(--space-3) calc(12px + var(--space-3));
      list-style: none;
    }
    .parts li {
      display: grid;
      grid-template-columns: minmax(0, 15rem) minmax(80px, 1fr) 5rem;
      align-items: center;
      gap: var(--space-3);
      padding-block: 5px;
      font-size: var(--text-sm);
    }
    .track {
      position: relative;
      height: 10px;
      background: linear-gradient(var(--rule-control), var(--rule-control)) 50% 0 / 1px 100%
        no-repeat;
    }
    .bar {
      position: absolute;
      top: 2px;
      height: 6px;
      min-width: 1px;
      background: var(--ink-2);
    }
    /* What no cause covers is drawn open, so it reads apart without colour. */
    [data-part='unexplained'] .bar {
      background: none;
      outline: 1px solid var(--ink);
      outline-offset: -1px;
    }
    .value {
      text-align: right;
    }
    details > p {
      padding: 0 0 var(--space-3) calc(12px + var(--space-3));
    }

    @include bp.phone {
      .parts,
      details > p {
        padding-left: 0;
      }
      .parts li {
        grid-template-columns: minmax(0, 1fr) auto;
        gap: 2px var(--space-3);
      }
      .track {
        grid-row: 2;
        grid-column: 1 / -1;
      }
      summary {
        grid-template-columns: 12px minmax(0, 1fr) auto;
      }
      summary app-status-pill {
        grid-column: 2 / -1;
        justify-self: start;
      }
    }
  `,
})
export class GapMonths {
  readonly months = input.required<readonly GapMonthView[]>();

  protected readonly rows = computed(() =>
    this.months().map((m) => ({
      month: m.month,
      name: monthName(m.month),
      gap: percent(m.gap_bps),
      limit: formatPercent(m.limit_bps / 10_000),
      explained: m.explained,
      bars: gapBars(m),
    })),
  );
}
