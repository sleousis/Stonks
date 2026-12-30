import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';

import { ServerClockService } from '../../core/http/server-clock';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { HomeStore } from './home-store';
import { type ExchangeRow, exchangeRow } from './markets-view';

const MINUTE_MS = 60_000;

/**
 * Whether the exchanges you use are open and when that changes
 * (REQ-UX-TODAY-13), most used first, in your own time. The rail above
 * follows one market. This list is for a person who holds names on several.
 * It turns over by itself on the minute. A state whose known times are both
 * past is left out until the page's next refresh knows what follows.
 */
@Component({
  selector: 'app-exchanges-section',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, LoadingState, StatusPill],
  template: `
    @if (shown && !store.markets.error()) {
      <section class="page-section" aria-labelledby="home-exchanges">
        <header class="section-head">
          <h2 id="home-exchanges">{{ 'Exchanges' | t }}</h2>
        </header>
        @if (!view()) {
          <div class="section-body">
            <app-loading-state [label]="'Loading exchange hours' | t" [rows]="2" />
          </div>
        } @else {
          <ul class="list" [attr.aria-label]="'Exchanges' | t">
            @for (e of rows(); track e.calendar) {
              <li>
                <span class="name">{{ e.name }}</span>
                <app-status-pill
                  status="open"
                  [label]="e.open ? ('Open now' | t) : ('Closed now' | t)"
                  [tone]="e.open ? 'positive' : 'neutral'"
                  form="lamp"
                />
                <span class="when num-text">{{ e.when }}</span>
                @if (e.left) {
                  <span class="left num">{{ e.left }}</span>
                }
              </li>
            }
          </ul>
          @if (rows().length === 0) {
            <p class="hint">{{ 'The hours of your exchanges are not known right now.' | t }}</p>
          } @else if (!view()?.follows_exchanges) {
            <p class="hint">
              {{
                'These are the usual ones. Yours take their place once you hold or watch something.'
                  | t
              }}
            </p>
          }
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .list {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: 2px var(--space-3);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-md);
    }
    .name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .when {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .left {
      justify-self: end;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .hint {
      padding-top: var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class ExchangesSection {
  protected readonly shown = true;
  protected readonly store = inject(HomeStore);
  /** Open or closed is read on the server's clock (REQ-UX-RESIL-10). */
  private readonly clock = inject(ServerClockService);
  private readonly now = signal(this.clock.now());

  protected readonly view = computed(() =>
    this.store.markets.hasValue() ? this.store.markets.value() : null,
  );
  protected readonly rows = computed(() =>
    (this.view()?.exchanges ?? [])
      .map((e) => exchangeRow(e, this.now()))
      .filter((e): e is ExchangeRow => e !== null),
  );

  constructor() {
    this.store.need('markets');
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = () => {
      this.now.set(this.clock.now());
      timer = setTimeout(tick, MINUTE_MS - (this.clock.now() % MINUTE_MS));
    };
    timer = setTimeout(tick, MINUTE_MS - (this.clock.now() % MINUTE_MS));
    inject(DestroyRef).onDestroy(() => clearTimeout(timer));
    // A new answer is read against the time it came at, not the last minute.
    effect(() => {
      if (this.view()) untracked(() => this.now.set(this.clock.now()));
    });
  }
}
