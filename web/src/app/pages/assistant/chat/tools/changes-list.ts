import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Outcome } from '../../../../api/assistant-events';
import { isAppPath } from '../../../../shared/markdown/sanitize';
import { COPY } from '../copy';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';

/**
 * "Changes in this turn" at the end of an answer that changed data, each
 * linking to what changed (CHAT-TOOL-15), with Undo where an inverse exists.
 */
@Component({
  selector: 'app-changes-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink],
  template: `
    @if (changes().length) {
      <section class="changes" [attr.aria-label]="heading">
        <h4 class="title">{{ heading }}</h4>
        <ul>
          @for (c of changes(); track c.toolCallId) {
            <li>
              @if (c.link && internal(c.link)) {
                <a [routerLink]="c.link">{{ c.summary }}</a>
              } @else {
                <span>{{ c.summary }}</span>
              }
              <button type="button" class="ghost" (click)="show.emit(c.toolCallId)">
                {{ 'Show step' | t }}
              </button>
              @if (c.undone) {
                <span class="undone">{{ undoneWord }}</span>
              } @else if (c.undo) {
                <button type="button" class="ghost" (click)="undo.emit(c.toolCallId)">
                  {{ 'Undo' | t }}
                </button>
              }
            </li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    .changes {
      margin-top: var(--space-3);
      border-top: 1px solid var(--rule);
      padding-top: var(--space-2);
    }
    .title {
      margin: 0 0 var(--space-1);
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      min-height: 36px;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    a {
      color: var(--accent);
    }
    .undone {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .ghost {
      min-height: 32px;
      padding: 0 var(--space-2);
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .ghost:focus-visible,
    a:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .ghost {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class ChangesList {
  readonly changes = input.required<Outcome['changes']>();
  readonly show = output<string>();
  readonly undo = output<string>();
  protected readonly heading = COPY['C-TOOL-15'];
  protected readonly undoneWord = COPY['C-TOOL-26'];
  protected internal(link: string): boolean {
    return isAppPath(link);
  }
}
