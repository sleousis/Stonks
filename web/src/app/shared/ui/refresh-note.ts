import { ChangeDetectionStrategy, Component, output } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * A refresh failed but the last answer is still on screen: one sentence and
 * Try again, above what it is about (REQ-STRAT-STATE-6). Goes with
 * `keepLoaded()`.
 *
 *   @if (board.error()) { <app-refresh-note (retry)="board.reload()" /> }
 */
@Component({
  selector: 'app-refresh-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="callout" data-tone="warn" role="status">
      <span>{{ 'Could not refresh. This is what loaded last.' | t }}</span>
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
  readonly retry = output<void>();
}
