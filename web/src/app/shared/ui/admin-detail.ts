import { ChangeDetectionStrategy, Component, input } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * The raw error behind a plain sentence, folded under "Details for admins"
 * (REQ-DATA-SURF-14). The API sends the raw text to admins only, so this
 * renders nothing for anyone else.
 *
 *   <app-admin-detail [text]="check.error_detail" />
 */
@Component({
  selector: 'app-admin-detail',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (text()) {
      <details>
        <summary>
          <span class="disclosure-chev" aria-hidden="true"></span>
          {{ 'Details for admins' | t }}
        </summary>
        <p class="raw">{{ text() }}</p>
      </details>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      width: fit-content;
      min-height: 24px;
      color: var(--ink-2);
      font-size: var(--text-sm);
      cursor: pointer;
      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .raw {
      margin: 0;
      color: var(--ink-2);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
      white-space: pre-wrap;
    }
  `,
})
export class AdminDetail {
  readonly text = input<string | null | undefined>(null);
}
