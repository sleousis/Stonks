import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { PanelSheet } from './panel-sheet';
import { SHORTCUT_SHEET } from './shortcuts';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/**
 * Every key the chat knows, with what it does (CHAT-KEY-6). Opened with
 * Ctrl+/ (Cmd+/ on a Mac) or from the More sheet, so no key is the only
 * way to find it. Single keys are marked, and say so when they are off.
 */
@Component({
  selector: 'app-shortcut-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet],
  template: `
    <app-panel-sheet [open]="open()" [title]="'Keyboard shortcuts' | t" (dismiss)="dismiss.emit()">
      <table class="keys">
        <caption class="visually-hidden">
          {{
            'Keyboard shortcuts' | t
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ 'Keys' | t }}</th>
            <th scope="col">{{ 'What it does' | t }}</th>
          </tr>
        </thead>
        <tbody>
          @for (r of rows(); track r.keys + r.action) {
            <tr>
              <td>
                <kbd class="num">{{ r.keys }}</kbd>
              </td>
              <td>
                {{ r.action }}
                @if (r.note) {
                  <span class="note"
                    >{{ r.note }}{{ singleKeys() ? '' : (', off in settings' | t) }}</span
                  >
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
    </app-panel-sheet>
  `,
  styles: `
    .keys {
      width: 100%;
      border-collapse: collapse;
    }
    th {
      padding: 0 0 var(--space-2);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      text-align: left;
    }
    td {
      padding: var(--space-2) var(--space-2) var(--space-2) 0;
      border-top: 1px solid var(--rule);
      vertical-align: top;
    }
    kbd {
      white-space: nowrap;
      font-size: var(--text-xs);
    }
    .note {
      display: block;
      color: var(--muted);
      font-size: var(--text-xs);
    }
  `,
})
export class ShortcutSheet {
  readonly open = input(false);
  readonly mac = input(false);
  readonly singleKeys = input(true);
  readonly dismiss = output<void>();
  protected readonly rows = computed(() => SHORTCUT_SHEET(this.mac()));
}
