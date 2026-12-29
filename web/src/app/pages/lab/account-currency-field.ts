import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { CURRENCIES } from '../insights/currencies';

/**
 * The one currency a test keeps its money in (REQ-LAB-DATA-15); shared by the
 * Lab forms and the Studio. '' leaves the choice to the server, which takes
 * the one most of the tickers trade in.
 *
 *   <app-account-currency-field idPrefix="bt" [value]="form().accountCurrency" (picked)="..." />
 */
@Component({
  selector: 'app-account-currency-field',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="field">
      <label [for]="idPrefix() + '-currency'">{{ 'Test currency' | t }}</label>
      <select
        class="input"
        [id]="idPrefix() + '-currency'"
        [attr.aria-describedby]="idPrefix() + '-currency-hint'"
        (change)="picked.emit($any($event.target).value)"
      >
        <option value="" [selected]="!value()">{{ 'Automatic' | t }}</option>
        @for (c of currencies; track c.code) {
          <option [value]="c.code" [selected]="value() === c.code">
            {{ c.code }} · {{ c.name | t }}
          </option>
        }
      </select>
      <span class="hint" [id]="idPrefix() + '-currency-hint'">
        {{
          'Cash and results are in this currency. Automatic takes the one most tickers trade in. Other shares are converted at the rate known each day.'
            | t
        }}
      </span>
    </div>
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
export class AccountCurrencyField {
  readonly idPrefix = input.required<string>();
  /** The code picked, or '' for the server's choice. */
  readonly value = input.required<string>();
  readonly picked = output<string>();
  protected readonly currencies = CURRENCIES;
}
