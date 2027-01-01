import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { PanelSheet } from './panel-sheet';
import { SHORTCUT_SHEET } from './shortcuts';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/**
 * Every key the chat knows, with what it does (CHAT-KEY-6). Opened with
 * Ctrl+/ (Cmd+/ on a Mac), "?" in an empty message box, the footer or the
 * More sheet, so no key is the only way to find it. Only single keys say
 * they can be turned off (F15).
 */
@Component({
  selector: 'app-shortcut-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet],
  template: `
    <app-panel-sheet [open]="open()" [title]="'Keyboard shortcuts' | t" (dismiss)="dismiss.emit()">
      <!-- A focus stop, so the arrow keys scroll a long list in every browser. -->
      <div class="keys-box" role="region" tabindex="0" [attr.aria-label]="'Keyboard shortcuts' | t">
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
                    <span class="note">{{ r.note }}</span>
                  }
                  @if (r.single) {
                    <span class="note"
                      >{{ 'Single key' | t
                      }}{{ singleKeys() ? '' : (', off in settings' | t) }}</span
                    >
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    </app-panel-sheet>
  `,
  styles: `
    .keys-box:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
      border-radius: var(--r-tag);
    }
    /* Fixed columns: a long key list wraps in its own cell instead of
       squeezing "What it does" to one letter a line. */
    .keys {
      width: 100%;
      border-collapse: collapse;
      table-layout: fixed;
    }
    th:first-child {
      width: 42%;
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
      white-space: normal;
      overflow-wrap: anywhere;
      text-align: start;
      -webkit-box-decoration-break: clone;
      box-decoration-break: clone;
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
