import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { formatAgo } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * A refresh failed but the last answer is still on screen: one sentence and
 * Try again, above what it is about (REQ-STRAT-STATE-6). Goes with
 * `keepLoaded()`.
 *
 *   @if (board.error()) { <app-refresh-note (retry)="board.reload()" /> }
 *
 * With `[at]` (from `loadedAt()`) it also says how old that answer is
 * (REQ-DATA-SURF-12).
 */
@Component({
  selector: 'app-refresh-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="callout" data-tone="warn" role="status">
      <span>
        {{
          ago()
            ? ('Could not refresh. This is what loaded {ago}.' | t: { ago: ago() ?? '' })
            : ('Could not refresh. This is what loaded last.' | t)
        }}
      </span>
      <button type="button" class="btn btn-compact" (click)="retry.emit()">
        {{ 'Try again' | t }}
      </button>
    </div>
  `,
  styles: `
    .callout {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin-block: var(--space-2);
    }
  `,
})
export class RefreshNote {
  /** When what is on screen was read (epoch ms), or null when not known. */
  readonly at = input<number | null>(null);
  readonly retry = output<void>();

  protected readonly ago = computed(() => {
    const at = this.at();
    return at === null ? null : formatAgo(new Date(at).toISOString());
  });
  });
}
