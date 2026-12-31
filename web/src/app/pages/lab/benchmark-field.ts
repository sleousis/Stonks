import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { HelpTip } from '../../shared/ui/help-tip';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import type { BenchmarkChoice, BenchmarkForm } from './lab-requests';

const CHOICES: readonly { value: BenchmarkChoice; label: string }[] = [
  { value: 'default', label: msg('Default') },
  { value: 'auto', label: msg('Auto: SPY.US, or the equal-weight universe') },
  { value: 'EW', label: msg('Equal-weight universe') },
  { value: 'ticker', label: msg('A ticker…') },
  { value: 'none', label: msg('None') },
];

/** What the run is compared with; shared by both lab forms. */
@Component({
  selector: 'app-benchmark-field',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [HelpTip, TickerInput, TranslatePipe],
  template: `
    <div class="field">
      <label [for]="idPrefix() + '-bench'"
        >{{ 'Benchmark' | t }} <app-help-tip term="benchmark"
      /></label>
      <select
        class="input"
        [id]="idPrefix() + '-bench'"
        [attr.aria-describedby]="idPrefix() + '-bench-hint'"
        (change)="patch.emit({ benchmark: $any($event.target).value })"
      >
        @for (c of choices; track c.value) {
          <option [value]="c.value" [selected]="value().benchmark === c.value">
            {{ c.label | t }}
          </option>
        }
      </select>
      <span class="hint" [id]="idPrefix() + '-bench-hint'">
        {{ 'Results show beta, alpha and excess return against it, on one chart.' | t }}
      </span>
    </div>
    @if (value().benchmark === 'ticker') {
      <!-- One ticker, through the console's one ticker field. -->
      <app-ticker-input
        [label]="'Benchmark ticker' | t"
        [placeholder]="'Ticker or name, e.g. QQQ' | t"
        [idPrefix]="idPrefix() + '-bench-ticker'"
        [single]="true"
        [tickers]="value().benchmarkTicker ? [value().benchmarkTicker.trim().toUpperCase()] : []"
        [error]="error()"
        (tickersChange)="patch.emit({ benchmarkTicker: $event[0] ?? '' })"
      />
    }
  `,
  styles: `
    :host {
      display: contents;
    }
    /* A longer hint in the field beside it must not stretch this one. */
    .field {
      align-content: start;
    }
  `,
})
export class BenchmarkField {
  readonly idPrefix = input.required<string>();
  readonly value = input.required<BenchmarkForm>();
  readonly error = input<string | null>(null);
  readonly patch = output<Partial<BenchmarkForm>>();
  protected readonly choices = CHOICES;
}
