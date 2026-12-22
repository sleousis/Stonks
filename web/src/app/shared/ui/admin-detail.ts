import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { CopyButton } from './copy-button';

/**
 * The raw error behind a plain sentence, folded under "Details for admins"
 * (REQ-DATA-SURF-14, REQ-UX-COPY-10), with Copy. The API sends the raw text
 * to admins only, and this hides it from everyone else as well.
 *
 *   <app-admin-detail [text]="check.error_detail" />
 */
@Component({
  selector: 'app-admin-detail',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CopyButton, TranslatePipe],
  template: `
    @if (shown(); as raw) {
      <details>
        <summary>
          <span class="disclosure-chev" aria-hidden="true"></span>
          {{ label() | t }}
        </summary>
        <code class="raw">{{ raw }}</code>
        <app-copy-button [text]="raw" [label]="copied" />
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
      display: block;
      margin: 0 0 var(--space-2);
      color: var(--ink-2);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
      white-space: pre-wrap;
    }
  `,
})
export class AdminDetail {
  private readonly session = inject(SessionService);
  readonly text = input<string | null | undefined>(null);
  /** The fold's name, marked with msg(). */
  readonly label = input(msg('Details for admins'));
  protected readonly copied = msg('error details');
  protected readonly shown = computed(() =>
    this.session.isAdmin() ? this.text()?.trim() || null : null,
  );
}
