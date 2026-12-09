import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  afterNextRender,
  inject,
  input,
  output,
  viewChild,
} from '@angular/core';

import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ANNOUNCER } from '../contracts';
import { COPY } from '../shell/copy';
import { LIST_STYLES } from './command-palette';

export type BtwState =
  | { kind: 'asking' }
  | { kind: 'waiting' }
  | { kind: 'answer'; text: string }
  | { kind: 'error'; text: string };

/**
 * A side question (/btw, spec 5.8): answered from this chat with no tools,
 * shown here and never saved. Copy and Close; Esc closes.
 */
@Component({
  selector: 'app-btw-popover',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <section
      #panel
      class="pop btw"
      tabindex="-1"
      [attr.aria-label]="title"
      (keydown.escape)="$event.preventDefault(); $event.stopPropagation(); closed.emit()"
    >
      <p class="group">{{ title }}</p>
      <p class="q">{{ question() }}</p>
      <div class="a" aria-live="polite">
        @switch (state().kind) {
          @case ('asking') {
            <p class="muted">{{ 'Answering' | t }}</p>
          }
          @case ('waiting') {
            <p class="muted">{{ waitText }}</p>
          }
          @case ('answer') {
            <p class="text">{{ answerText() }}</p>
          }
          @case ('error') {
            <p class="err">{{ answerText() }}</p>
          }
        }
      </div>
      <div class="acts">
        @if (state().kind === 'answer') {
          <button type="button" class="btn btn-compact" (click)="copyAnswer()">
            {{ 'Copy' | t }}
          </button>
        }
        <button type="button" class="btn btn-compact" (click)="closed.emit()">
          {{ 'Close' | t }}
        </button>
      </div>
    </section>
  `,
  styles: [
    LIST_STYLES,
    `
      .btw {
        padding: var(--space-2) var(--space-3) var(--space-3);
      }
      .btw:focus {
        outline: none;
      }
      .group {
        padding: 0 0 var(--space-1);
      }
      .q {
        margin: 0 0 var(--space-2);
        color: var(--ink-2);
        font-size: var(--text-sm);
      }
      .text {
        margin: 0;
        white-space: pre-wrap;
      }
      .muted {
        margin: 0;
        color: var(--muted);
      }
      .err {
        margin: 0;
        color: var(--down);
      }
      .acts {
        display: flex;
        justify-content: flex-end;
        gap: var(--space-2);
        margin-top: var(--space-3);
      }
    `,
  ],
})
export class BtwPopover {
  readonly question = input('');
  readonly state = input<BtwState>({ kind: 'asking' });
  readonly closed = output<void>();

  private readonly announcer = inject(ANNOUNCER);
  private readonly panel = viewChild<ElementRef<HTMLElement>>('panel');
  protected readonly title = COPY['C-BTW-1'];
  protected readonly waitText = COPY['C-BTW-2'];

  constructor() {
    afterNextRender(() => this.panel()?.nativeElement.focus());
  }

  protected answerText(): string {
    const s = this.state();
    return s.kind === 'answer' || s.kind === 'error' ? s.text : '';
  }

  protected async copyAnswer(): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.answerText());
      this.announcer.announce(COPY['C-A11Y-19']);
    } catch {
      // Selecting the text still works.
    }
  }
}
