import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { msg, t } from '../../core/i18n/translate';
import { ToastService } from '../../core/notify/toast.service';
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
 *   <app-watch-button [ticker]="row.ticker" icon />   in a table row
 */
@Component({
  selector: 'app-watch-button',
  imports: [PermissionNote, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '[attr.data-compact]': 'compact() || icon() ? "" : null',
    '[attr.data-icon]': 'icon() ? "" : null',
  },
  template: `
    @if (allowed()) {
      <button
        type="button"
        [class]="icon() ? 'watch icon-only' : 'btn watch'"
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
        <span [class.visually-hidden]="icon()">{{
          watching() ? ('Watching' | t) : ('Watch' | t)
        }}</span><span class="visually-hidden"> {{ ticker() }}</span>
      </button>
      <span class="visually-hidden" role="status">{{ said() }}</span>
      @if (failed() && !icon()) {
        <span class="failed" role="alert">{{
          'Your watchlist did not change. Try again.' | t
        }}</span>
      }
    } @else if (!compact() && !icon()) {
      <app-permission-note permission="portfolio.manage" [action]="watchAction" />
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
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
    // A row's own action: the 24px check or plus after the ticker, a full
    // 44px press area on touch without making the row taller.
    .icon-only {
      position: relative;
      display: inline-grid;
      place-items: center;
      width: 24px;
      height: 24px;
      padding: 0;
      border: 0;
      border-radius: var(--r-ctl);
      background: none;
      color: var(--muted);
      cursor: pointer;

      &:hover {
        background: var(--hover);
        color: var(--ink);
      }

      &[aria-pressed='true'] {
        color: var(--accent);
      }

      &[disabled] {
        cursor: default;
        opacity: 0.5;
      }

      @include bp.coarse {
        &::after {
          content: '';
          position: absolute;
          inset: -10px;
        }
      }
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

  /** Only the plus or the check, for a ticker inside a table row. */
  readonly icon = input(false, { transform: (v: boolean | '') => v === '' || v });

  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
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
      // A row has no room for a sentence.
      if (this.icon()) this.toasts.error(t('Your watchlist did not change. Try again.'));
    } finally {
      this.busy.set(false);
    }
  }
}
