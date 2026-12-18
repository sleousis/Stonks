import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { PermissionNote } from '../ui/permission-note';

/**
 * One tap to watch a ticker (REQ-UX-NAV-10): it goes on the picked
 * watchlist, else your first one, and a list starts when you have none. A
 * second tap takes it off that list. People who cannot change lists
 * (viewers) read which role it needs instead (REQ-UX-ROLE-10), except in
 * compact rows, where the page around them says it once.
 *
 *   <app-watch-button [ticker]="row.ticker" compact />
 */
@Component({
  selector: 'app-watch-button',
  imports: [PermissionNote, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[attr.data-compact]': 'compact() ? "" : null' },
  template: `
    @if (allowed()) {
      <button
        type="button"
        class="btn watch"
        [class.btn-compact]="compact()"
        [attr.aria-pressed]="watching()"
        [disabled]="busy()"
        [title]="hint()"
        (click)="toggle()"
      >
        <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
          @if (watching()) {
            <path d="m3.5 8.5 3 3 6-7" stroke="currentColor" stroke-width="1.6" />
          } @else {
            <path d="M8 3.5v9M3.5 8h9" stroke="currentColor" stroke-width="1.6" />
          }
        </svg>
        {{ watching() ? ('Watching' | t) : ('Watch' | t)
        }}<span class="visually-hidden"> {{ ticker() }}</span>
      </button>
      <span class="visually-hidden" role="status">{{ said() }}</span>
      @if (failed()) {
        <span class="failed" role="alert">{{
          'Your watchlist did not change. Try again.' | t
        }}</span>
      }
    } @else if (!compact()) {
      <app-permission-note permission="portfolio.manage" [action]="watchAction" />
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      flex-wrap: wrap;
    }
    .watch {
      gap: var(--space-1);
    }
    .watch svg {
      width: 14px;
      height: 14px;
      flex: none;
    }
    .failed {
      font-size: var(--text-sm);
      color: var(--warn);
    }
  `,
})
export class WatchButton {
  readonly ticker = input.required<string>();
  /** The 32px row size, for tables and lists. */
  readonly compact = input(false, { transform: (v: boolean | '') => v === '' || v });

  private readonly session = inject(SessionService);
  private readonly lists = inject(WatchlistContextService);

  protected readonly watchAction = msg('Watch');
  protected readonly allowed = computed(() => this.session.can('portfolio.manage'));
  protected readonly watching = computed(() => this.lists.watching(this.ticker()));
  protected readonly busy = signal(false);
  protected readonly failed = signal(false);
  protected readonly said = signal('');
  protected readonly hint = computed(() => {
    const list = this.lists.target()?.name;
    if (this.watching()) {
      return list ? t('On {list}. Tap to take it off.', { list }) : '';
    }
    return list ? t('Add to {list}', { list }) : t('Start a watchlist with this ticker');
  });

  constructor() {
    void this.lists.load();
  }

  protected async toggle(): Promise<void> {
    this.busy.set(true);
    this.failed.set(false);
    try {
      const { added, list } = await this.lists.toggleWatch(this.ticker());
      const values = { ticker: this.ticker(), list };
      this.said.set(
        added ? t('{ticker} added to {list}', values) : t('{ticker} taken off {list}', values),
      );
    } catch {
      this.failed.set(true);
    } finally {
      this.busy.set(false);
    }
  }
}
