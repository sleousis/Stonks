import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { UniverseView, WatchlistView } from '../../../api/models';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { TickerInput } from '../../../shared/ui/ticker-input/ticker-input';
import { parseTickers } from '../lab-requests';
import type { Basket, BasketKind } from './factor-requests';

/**
 * Which names a factor is measured on: a stored universe, or the shared
 * ticker field (Add from offers My lists). A basket that names one of your
 * lists (an older link) shows as that list's tickers. The parent owns the value.
 *
 *   <app-basket-picker idPrefix="fv" [basket]="b()" [universes]="u" [watchlists]="w"
 *     [error]="errors()['basket']" (basketChange)="b.set($event)" />
 */
@Component({
  selector: 'app-basket-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TickerInput, TranslatePipe],
  template: `
    @let b = basket();
    <fieldset class="basket">
      <legend>{{ 'Tickers to test' | t }}</legend>
      <div class="kinds" role="radiogroup" [attr.aria-label]="'Tickers to test' | t">
        @for (k of kinds; track k.id) {
          <label class="kind">
            <input
              type="radio"
              [name]="idPrefix() + '-basket'"
              [value]="k.id"
              [checked]="shownKind() === k.id"
              (change)="set({ kind: k.id })"
            />
            {{ k.label | t }}
          </label>
        }
      </div>
      @switch (shownKind()) {
        @case ('universe') {
          @if (universesReady() && universes().length === 0) {
            <p class="none" [id]="idPrefix() + '-universe-none'">
              {{ 'No universes yet.' | t }}
              <a routerLink="/universes">{{ 'Make one on the Universes page' | t }}</a>{{
                ', or pick Tickers and add from My lists.' | t
              }}
            </p>
          } @else {
            <div class="field">
              <label [for]="idPrefix() + '-universe'">{{ 'Universe' | t }}</label>
              <select
                class="input"
                [id]="idPrefix() + '-universe'"
                [attr.aria-invalid]="!!error()"
                [attr.aria-describedby]="idPrefix() + '-basket-hint'"
                (change)="set({ universeId: $any($event.target).value })"
              >
                <option value="" [selected]="!b.universeId">{{ 'Pick a universe' | t }}</option>
                @for (u of universes(); track u.id) {
                  <option [value]="u.id" [selected]="u.id === b.universeId">
                    {{ universeLabel(u) }}
                  </option>
                }
              </select>
            </div>
          }
        }
        @case ('tickers') {
          <app-ticker-input
            [label]="'Tickers' | t"
            [placeholder]="'Ticker or name, or paste a list' | t"
            [idPrefix]="idPrefix() + '-tickers'"
            [tickers]="tickerList()"
            [error]="error() || null"
            [hint]="error() ? null : hint()"
            (tickersChange)="set({ kind: 'tickers', tickers: $event.join(', ') })"
          />
        }
      }
      <!-- The ticker field shows its own hint and error. -->
      @if (shownKind() !== 'tickers') {
        @if (error(); as e) {
          <span class="error" [id]="idPrefix() + '-basket-hint'">{{ e }}</span>
        } @else if (!(shownKind() === 'universe' && universesReady() && universes().length === 0)) {
          <span class="hint" [id]="idPrefix() + '-basket-hint'">{{ hint() }}</span>
        }
      }
    </fieldset>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .basket {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
    }
    legend {
      padding: 0;
      margin-bottom: var(--space-1);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .none {
      margin: 0;
      font-size: var(--text-sm);
      color: var(--ink-2);
      /* A taller target that takes no room. Only phones get the full 44px:
         on a desktop it would reach into the choices above. */
      a {
        --reach: var(--space-1);
        display: inline-block;
        padding-block: var(--reach);
        margin-block: calc(-1 * var(--reach));
        @include bp.phone {
          --reach: var(--space-3);
        }
        @include bp.coarse {
          --reach: var(--space-3);
        }
      }
    }
    .kinds {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-4);
    }
    .kind {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 32px;
      cursor: pointer;
      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class BasketPicker {
  readonly idPrefix = input.required<string>();
  readonly basket = input.required<Basket>();
  readonly universes = input<readonly UniverseView[]>([]);
  readonly watchlists = input<readonly WatchlistView[]>([]);
  /** The universe list has loaded, so an empty list means none exist. */
  readonly universesReady = input(false);
  readonly error = input<string | null | undefined>(null);
  readonly basketChange = output<Basket>();

  /** The field's tickers; a list basket shows its list's tickers. */
  protected readonly tickerList = computed(() => {
    const b = this.basket();
    if (b.kind === 'watchlist') {
      return [...(this.watchlists().find((w) => w.id === b.watchlistId)?.tickers ?? [])];
    }
    return parseTickers(b.tickers);
  });
  /** A list basket reads as Tickers: the list's names fill the field. */
  protected readonly shownKind = computed<BasketKind>(() =>
    this.basket().kind === 'watchlist' ? 'tickers' : this.basket().kind,
  );

  /**
   * Two choices, as on every lab form (F54): a stored universe read point in
   * time, or the shared ticker field, whose Add from offers My lists, an
   * index or a universe's members today.
   */
  protected readonly kinds: readonly { id: BasketKind; label: string }[] = [
    { id: 'universe', label: msg('Universe') },
    { id: 'tickers', label: msg('Tickers') },
  ];

  protected universeLabel(u: UniverseView): string {
    const name = u.name || u.id;
    return u.member_count == null ? name : t('{name}, {n} names', { name, n: u.member_count });
  }

  protected hint(): string {
    switch (this.shownKind()) {
      case 'universe':
        return t('Point in time: a name counts only while it was a member.');
      default:
        return t('Rankings need about 10 names or more. Add a list or index to start fast.');
    }
  }

  protected set(patch: Partial<Basket>): void {
    this.basketChange.emit({ ...this.basket(), ...patch });
  }
}
