import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  resource,
} from '@angular/core';

import { LabService } from '../../api/lab.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { feeWords } from '../portfolios/coins-sheet';

/**
 * Whose fees the coins in a test pay (REQ-LEAD-COIN-1); shared by the Lab
 * forms and the Studio, and shown only when the test has a coin. '' leaves it
 * to the server: the exchange of the person's portfolio, else the highest fee.
 *
 *   <app-coin-fees-field idPrefix="bt" [value]="form().coinFees" (picked)="..." />
 */
@Component({
  selector: 'app-coin-fees-field',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="field">
      <label [for]="idPrefix() + '-coin-fees'">{{ 'Coins pay the fees of' | t }}</label>
      <select
        class="input"
        [id]="idPrefix() + '-coin-fees'"
        [attr.aria-describedby]="idPrefix() + '-coin-fees-hint'"
        (change)="picked.emit($any($event.target).value)"
      >
        <option value="" [selected]="!value()">{{ 'The exchange of your portfolio' | t }}</option>
        @for (f of fees(); track f.name) {
          <option [value]="f.name" [selected]="value() === f.name">{{ f.label }}</option>
        }
      </select>
      <span class="hint" [id]="idPrefix() + '-coin-fees-hint'">{{ hint() }}</span>
    </div>
  `,
  styles: `
    :host {
      display: contents;
    }
    .field {
      align-content: start;
    }
  `,
})
export class CoinFeesField {
  private readonly lab = inject(LabService);

  readonly idPrefix = input.required<string>();
  /** The exchange picked, or '' for the portfolio's own. */
  readonly value = input.required<string>();
  readonly picked = output<string>();

  private readonly loaded = resource({ loader: () => this.lab.cryptoExchanges() });
  protected readonly fees = computed(() => (this.loaded.hasValue() ? this.loaded.value() : []));
  protected readonly hint = computed(() => {
    const found = this.fees().find((f) => f.name === this.value());
    return found
      ? feeWords(found, null)
      : t('With no exchange chosen there, the test uses the highest fee.');
  });
}
