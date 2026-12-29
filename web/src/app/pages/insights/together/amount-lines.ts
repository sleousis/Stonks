import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
  linkedSignal,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { TickerInput } from '../../../shared/ui/ticker-input/ticker-input';
import { settleTickerFields } from '../../ticker-settle';
import type { TypedName } from './together-model';

/**
 * Names with money in each: the console's ticker field, and one amount per
 * name under it. Used for a typed list and for a basket.
 */
@Component({
  selector: 'app-amount-lines',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TickerInput, TranslatePipe],
  template: `
    <app-ticker-input
      [label]="label()"
      [idPrefix]="idPrefix()"
      [hint]="hint()"
      [max]="max()"
      [allowSave]="false"
      [tickers]="tickers()"
      (tickersChange)="setTickers($event)"
      (unresolvedChange)="unknown.set($event)"
    />
    @if (amounts() && names().length) {
      <ul [attr.aria-label]="'Amount for each name' | t">
        @for (n of names(); track n.ticker) {
          <li>
            <label class="ticker" [for]="idPrefix() + '-amount-' + $index">{{ n.ticker }}</label>
            <input
              class="input num"
              type="number"
              inputmode="decimal"
              min="0"
              step="any"
              autocomplete="off"
              [id]="idPrefix() + '-amount-' + $index"
              [attr.aria-label]="amountLabel(n.ticker)"
              [value]="n.amount ?? ''"
              (input)="setAmount(n.ticker, $any($event.target).value)"
            />
            <span class="unit" aria-hidden="true">{{ currency() }}</span>
          </li>
        }
      </ul>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    ul {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-3) 0 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      grid-template-columns: minmax(6rem, 1fr) minmax(0, 11rem) 2.5rem;
      align-items: center;
      gap: var(--space-2);
    }
    label {
      overflow-wrap: anywhere;
    }
    .input {
      text-align: right;
    }
    .unit {
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class AmountLines {
  readonly names = input.required<readonly TypedName[]>();
  readonly label = input.required<string>();
  readonly idPrefix = input.required<string>();
  /** The currency of the amounts, beside each field. */
  readonly currency = input<string | null>(null);
  readonly hint = input<string | null>(null);
  readonly max = input(25);
  /** Off: names only, with the same money in each. */
  readonly amounts = input(true);
  readonly namesChange = output<TypedName[]>();

  private readonly field = viewChild(TickerInput);
  protected readonly unknown = signal<string[]>([]);
  /** The names as last edited. The input catches up only at the next render, so
   * two quick edits that both started from it would lose the first one. */
  private readonly current = linkedSignal(() => this.names());

  protected readonly tickers = computed(() => this.names().map((n) => n.ticker));

  /** Waits for typed codes to be checked, then says what stops a submit. */
  async problem(): Promise<string | null> {
    await settleTickerFields([this.field()]);
    const unknown = this.unknown();
    if (!unknown.length) return null;
    return unknown.length === 1
      ? t('{ticker} matches no instrument. Fix or remove it.', { ticker: unknown[0] })
      : t('{n} tickers match no instrument. Fix or remove them.', { n: unknown.length });
  }

  protected amountLabel(ticker: string): string {
    return this.currency()
      ? t('Amount for {ticker} in {currency}', { ticker, currency: this.currency() })
      : t('Amount for {ticker}', { ticker });
  }

  protected setTickers(tickers: string[]): void {
    const known = new Map(this.current().map((n) => [n.ticker, n]));
    this.edit(tickers.map((ticker) => known.get(ticker) ?? { ticker }));
  }

  protected setAmount(ticker: string, raw: string): void {
    const amount = Number(raw);
    this.edit(
      this.current().map((n) =>
        n.ticker !== ticker ? n : amount > 0 ? { ticker, amount } : { ticker },
      ),
    );
  }

  private edit(names: TypedName[]): void {
    this.current.set(names);
    this.namesChange.emit(names);
  }
}
