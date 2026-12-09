import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { COPY, copy } from '../shell/copy';
import type { PaletteRow } from './commands';

/**
 * The look every composer list shares (palette, mentions, history): an inline
 * list anchored above the message box, never a modal (F9). Rows are 44 px on
 * a touch screen; the highlighted row is cobalt-tinted because it is where
 * you act next.
 */
export const LIST_STYLES = `
  :host {
    position: absolute;
    inset: auto 0 calc(100% + var(--space-1)) 0;
    z-index: 5;
    display: block;
  }
  .pop {
    max-height: min(46vh, 22rem);
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: var(--space-1) 0;
    border: 1px solid var(--rule-control);
    border-radius: var(--r-sheet);
    background: var(--raise);
    box-shadow:
      0 1px 2px rgb(14 17 22 / 6%),
      0 16px 40px -12px rgb(14 17 22 / 22%);
  }
  .group {
    margin: 0;
    padding: var(--space-2) var(--space-3) var(--space-1);
    color: var(--muted);
    font-size: var(--text-xs);
    font-weight: var(--weight-label);
  }
  .opt {
    display: grid;
    grid-template-columns: minmax(7rem, max-content) 1fr;
    align-items: baseline;
    gap: var(--space-1) var(--space-3);
    min-height: 36px;
    padding: var(--space-1) var(--space-3);
    color: var(--ink);
    cursor: pointer;
  }
  .opt[aria-selected='true'] {
    background: var(--accent-soft);
  }
  .opt[aria-selected='true'] .name {
    color: var(--accent);
  }
  .name {
    font-family: var(--font-mono);
    font-size: var(--text-sm);
    white-space: nowrap;
  }
  .alias,
  .hint {
    margin-left: var(--space-2);
    color: var(--muted);
    font-size: var(--text-xs);
  }
  .about {
    min-width: 0;
    overflow: hidden;
    color: var(--ink-2);
    font-size: var(--text-sm);
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .empty {
    margin: 0;
    padding: var(--space-2) var(--space-3);
    color: var(--ink-2);
    font-size: var(--text-sm);
  }
  @media (pointer: coarse) {
    .opt {
      min-height: var(--touch-min);
    }
  }
  @media (max-width: 480px) {
    .opt {
      grid-template-columns: 1fr;
      gap: 0;
    }
  }
`;

/**
 * The slash palette (spec 5.7): Commands, then Skills, filtered as you type.
 * The composer keeps focus and drives it with aria-activedescendant; this
 * only draws the rows and reports a pointer pick.
 */
@Component({
  selector: 'app-command-palette',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (!rows().length) {
      <div class="pop">
        <p class="empty" [id]="listId()">{{ noneText() }}</p>
      </div>
    } @else {
      <div class="pop" role="listbox" [id]="listId()" [attr.aria-label]="label">
        @for (g of groups(); track g.id) {
          <div role="group" [attr.aria-labelledby]="listId() + '-' + g.id">
            <p class="group" role="presentation" [id]="listId() + '-' + g.id">{{ g.label }}</p>
            @for (r of g.rows; track r.row.key) {
              <!-- Options take virtual focus: the text box moves through them with aria-activedescendant. -->
              <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
              <div
                class="opt"
                role="option"
                [id]="optionId(r.index)"
                [attr.aria-selected]="r.index === active()"
                (pointerdown)="$event.preventDefault()"
                (pointerenter)="hover.emit(r.index)"
                (click)="pick.emit(r.index)"
              >
                <span class="name"
                  >/{{ r.row.name }}
                  @for (a of r.row.aliases; track a) {
                    <span class="alias">/{{ a }}</span>
                  }
                  @if (r.row.argHint) {
                    <span class="hint" aria-hidden="true">{{ r.row.argHint }}</span>
                  }
                </span>
                <span class="about">{{ r.row.description }}</span>
              </div>
            }
          </div>
        }
      </div>
    }
  `,
  styles: LIST_STYLES,
})
export class CommandPalette {
  readonly rows = input<readonly PaletteRow[]>([]);
  readonly active = input(-1);
  readonly query = input('');
  readonly listId = input('palette');
  readonly pick = output<number>();
  readonly hover = output<number>();

  protected readonly label = COPY['C-CMD-label'];
  protected readonly noneText = computed(() => copy.cmdNone(this.query()));
  protected readonly groups = computed(() => {
    const out: { id: string; label: string; rows: { row: PaletteRow; index: number }[] }[] = [];
    this.rows().forEach((row, index) => {
      const id = row.group;
      let g = out.find((x) => x.id === id);
      if (!g) {
        g = {
          id,
          label: id === 'commands' ? COPY['C-CMD-group-commands'] : COPY['C-CMD-group-skills'],
          rows: [],
        };
        out.push(g);
      }
      g.rows.push({ row, index });
    });
    return out;
  });

  optionId(i: number): string {
    return `${this.listId()}-opt-${i}`;
  }
}
