import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { IntervalInfo } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { type FormErrors, type WindowForm, parseTickers } from './lab-requests';

/** The bar sizes most research needs; the rest stay in the full lab forms. */
export const COMMON_INTERVALS: readonly string[] = ['1d', '1w', '1h', '15m', '5m'];

const UNIT_WORDS: Readonly<Record<string, [string, string]>> = {
  m: [msg('Every minute'), msg('Every {n} minutes')],
  h: [msg('Hourly'), msg('Every {n} hours')],
  d: [msg('Daily'), msg('Every {n} days')],
  w: [msg('Weekly'), msg('Every {n} weeks')],
  mo: [msg('Monthly'), msg('Every {n} months')],
};

/** A bar size in words (F60): "1d" reads "Daily", "15m" "Every 15 minutes". */
export function intervalWords(code: string): string {
  const m = /^(\d+)(mo|m|h|d|w)$/.exec(code);
  if (!m) return code;
  const n = Number(m[1]);
  const [one, many] = UNIT_WORDS[m[2]];
  return n === 1 ? t(one) : t(many, { n });
}

const UNIT_NAMES: Readonly<Record<string, string>> = {
  m: msg('minutes'),
  h: msg('hours'),
  d: msg('days'),
  w: msg('weeks'),
  mo: msg('months'),
};

/** What one step of a bar size is called, for "Look ahead (days)". */
export function barUnit(code: string): string {
  const m = /^(\d+)(mo|m|h|d|w)$/.exec(code);
  if (!m) return t('bars');
  const unit = t(UNIT_NAMES[m[2]]);
  return m[1] === '1' ? unit : t('bars of {n} {unit}', { n: m[1], unit });
}

/** Tickers, date window and bar interval: the inputs both lab forms share. */
@Component({
  selector: 'app-window-fields',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerInput, TranslatePipe],
  template: `
    @let p = idPrefix();
    @if (showTickers()) {
      <app-ticker-input
        class="tickers"
        [idPrefix]="p + '-tickers'"
        [label]="tickersLabel() | t"
        [tickers]="tickerList()"
        [error]="errors()['tickers'] ?? null"
        [hint]="errors()['tickers'] ? null : (tickersHint() | t)"
        (tickersChange)="patch.emit({ tickers: $event.join(', ') })"
        (unresolvedChange)="unresolved.emit($event)"
      />
    }
    @if (showWindow()) {
      <div class="row" [class.two]="!showInterval()">
        <div class="field">
          <label [for]="p + '-start'">{{ 'Start' | t }}</label>
          <input
            class="input num"
            type="date"
            [id]="p + '-start'"
            [value]="value().start"
            [attr.aria-invalid]="!!errors()['start']"
            [attr.aria-describedby]="errors()['start'] ? p + '-start-error' : null"
            (input)="patch.emit({ start: $any($event.target).value })"
          />
          @if (errors()['start']; as e) {
            <span class="error" [id]="p + '-start-error'">{{ e }}</span>
          }
        </div>
        <div class="field">
          <label [for]="p + '-end'">{{ 'End' | t }}</label>
          <input
            class="input num"
            type="date"
            [id]="p + '-end'"
            [value]="value().end"
            [attr.aria-invalid]="!!errors()['end']"
            [attr.aria-describedby]="errors()['end'] ? p + '-end-error' : null"
            (input)="patch.emit({ end: $any($event.target).value })"
          />
          @if (errors()['end']; as e) {
            <span class="error" [id]="p + '-end-error'">{{ e }}</span>
          }
        </div>
        @if (showInterval()) {
          <div class="field">
            <label [for]="p + '-interval'">{{ 'Price bars' | t }}</label>
            <select
              class="input"
              [id]="p + '-interval'"
              (change)="patch.emit({ interval: $any($event.target).value })"
            >
              @for (i of intervalOptions(); track i.code) {
                <option [value]="i.code" [selected]="i.code === value().interval">
                  {{ words(i.code) }}
                </option>
              }
            </select>
          </div>
        }
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
    }
    .row {
      display: grid;
      gap: var(--space-4);
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .row > :last-child {
      grid-column: 1 / -1;
    }
    @include bp.from-tablet {
      .row {
        grid-template-columns: repeat(3, minmax(0, 1fr));
      }
      .row > :last-child {
        grid-column: auto;
      }
    }
    // Start and End only (no interval): two equal columns everywhere.
    .row.two {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .row.two > :last-child {
      grid-column: auto;
    }
    .field {
      align-content: start;
      min-width: 0;
    }
    input[type='date'] {
      min-width: 0;
    }
  `,
})
export class WindowFields {
  readonly value = input.required<WindowForm>();
  readonly errors = input<FormErrors>({});
  readonly intervals = input<readonly IntervalInfo[]>([]);
  readonly idPrefix = input('window');
  /** Hidden when a stored universe replaces the typed tickers. */
  readonly showTickers = input(true);
  /** Off in the simple test, which always uses daily bars. */
  readonly showInterval = input(true);
  /** Off in the simple test, which states its window in words instead. */
  readonly showWindow = input(true);
  /** Offer only the common bar sizes (Sweep, Signal check). */
  readonly commonIntervals = input(false);
  /** The tickers field's label: "Tickers to test" on every lab form. */
  readonly tickersLabel = input(msg('Tickers to test'));
  readonly tickersHint = input(
    msg('Type a ticker or name, or paste a list. Each needs price history in our data.'),
  );
  readonly patch = output<Partial<WindowForm>>();
  /** Typed codes no instrument matched: the form holds its submit while any are left. */
  readonly unresolved = output<string[]>();

  /** The typed text as canonical ids; equal lists keep their identity. */
  protected readonly tickerList = computed(() => parseTickers(this.value().tickers), {
    equal: sameList,
  });

  protected readonly words = intervalWords;

  /** Falls back to daily bars while the catalog loads (or if it failed). */
  protected intervalOptions(): readonly IntervalInfo[] {
    const all = this.intervals();
    const list = this.commonIntervals()
      ? all.filter((i) => COMMON_INTERVALS.includes(i.code) || i.code === this.value().interval)
      : all;
    return list.length ? list : [{ code: '1d', is_intraday: false, seconds: 86_400 }];
  }
}

function sameList(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((t, i) => t === b[i]);
}
