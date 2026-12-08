import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { COPY, copy } from './copy';
import { PanelSheet } from './panel-sheet';

/** One of your sent messages, as Rewind lists it. */
export interface RewindRow {
  id: number;
  text: string;
  createdAt: number;
}

export type RewindAction =
  | { kind: 'restore'; messageId: number; text: string }
  | { kind: 'summarize_from'; messageId: number; note: string }
  | { kind: 'summarize_upto'; messageId: number; note: string };

/**
 * Rewind (Esc Esc on an empty box, /rewind, spec 5.8): your sent messages,
 * newest first. Picking one shows what can happen from there: restore the
 * conversation to it (an edit in place, so the old branch stays reachable),
 * or summarize from or up to it. Changes made after it are listed and stay.
 * A dialog sheet; focus starts on the newest row and goes back to the
 * message box on close.
 */
@Component({
  selector: 'app-rewind-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PanelSheet, TranslatePipe],
  template: `
    <app-panel-sheet [open]="open()" [title]="title" (dismiss)="dismiss.emit()">
      @if (!rows().length) {
        <p class="muted">{{ noneText }}</p>
      } @else {
        <ul class="rows">
          @for (r of rows(); track r.id) {
            <li>
              <button
                type="button"
                class="row"
                [attr.aria-expanded]="picked() === r.id"
                [attr.aria-controls]="'rw-acts-' + r.id"
                (click)="pick(r.id)"
              >
                <time class="num">{{ when(r.createdAt) }}</time>
                <span class="first">{{ firstLine(r.text) }}</span>
              </button>
              @if (picked() === r.id) {
                <div class="acts" [id]="'rw-acts-' + r.id">
                  @if (changes().length) {
                    <p class="changes">{{ changesText() }}</p>
                  }
                  <button type="button" class="act" (click)="restore(r)">
                    {{ text.restore }}
                  </button>
                  <button type="button" class="act" (click)="summarize('summarize_from', r)">
                    {{ text.from }}
                  </button>
                  <button type="button" class="act" (click)="summarize('summarize_upto', r)">
                    {{ text.upto }}
                  </button>
                  <label class="note">
                    <span>{{ text.note }}</span>
                    <input
                      class="input"
                      type="text"
                      maxlength="400"
                      [value]="note()"
                      (input)="note.set($any($event.target).value)"
                    />
                  </label>
                  <button type="button" class="act quiet" (click)="dismiss.emit()">
                    {{ text.never }}
                  </button>
                </div>
              }
            </li>
          }
        </ul>
      }
    </app-panel-sheet>
  `,
  styles: `
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      display: grid;
      grid-template-columns: max-content 1fr;
      align-items: baseline;
      gap: var(--space-3);
      width: 100%;
      min-height: var(--row-h);
      padding: var(--space-2) var(--space-1);
      border: 0;
      border-bottom: 1px solid var(--rule);
      background: transparent;
      color: var(--ink);
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .row[aria-expanded='true'] {
      background: var(--sunk);
    }
    .row:focus-visible,
    .act:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: -2px;
    }
    .num {
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
    }
    .first {
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .acts {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-2) var(--space-1) var(--space-3);
      border-bottom: 1px solid var(--rule);
    }
    .act {
      min-height: 36px;
      padding: 0 var(--space-2);
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--accent);
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .act:hover {
      background: var(--accent-soft);
    }
    .act.quiet {
      color: var(--ink-2);
    }
    .note {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-1) var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .changes {
      margin: 0 0 var(--space-1);
      padding: 0 var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .muted {
      color: var(--ink-2);
    }
    @media (pointer: coarse) {
      .act,
      .row {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class RewindSheet {
  readonly open = input(false);
  /** Your sent messages, any order; the sheet lists them newest first. */
  readonly messages = input<readonly RewindRow[]>([]);
  readonly timeZone = input('Europe/Berlin');
  /** What was changed after a message (research writes), for the note under it. */
  readonly impact = input<(messageId: number) => Promise<readonly { summary: string }[]>>(
    async () => [],
  );
  readonly chosen = output<RewindAction>();
  readonly dismiss = output<void>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  protected readonly title = COPY['C-REWIND-1'];
  protected readonly noneText = COPY['C-REWIND-none'];
  protected readonly text = {
    restore: COPY['C-REWIND-2'],
    from: COPY['C-REWIND-3'],
    upto: COPY['C-REWIND-4'],
    never: COPY['C-REWIND-6'],
    note: COPY['C-REWIND-7'],
  };
  protected readonly rows = computed(() =>
    [...this.messages()].sort((a, b) => b.createdAt - a.createdAt || b.id - a.id),
  );
  protected readonly picked = signal<number | null>(null);
  protected readonly note = signal('');
  protected readonly changes = signal<readonly { summary: string }[]>([]);
  protected readonly changesText = computed(() =>
    copy.rewindChanges(
      this.changes()
        .map((c) => c.summary)
        .join(', '),
    ),
  );

  constructor() {
    effect(() => {
      if (!this.open()) return;
      untracked(() => {
        this.picked.set(null);
        this.note.set('');
        this.changes.set([]);
        // Focus the newest row once the dialog shows (spec 5.9).
        setTimeout(() => {
          const first = (this.host.nativeElement as HTMLElement).querySelector<HTMLElement>(
            'dialog[open] .row',
          );
          first?.focus();
        });
      });
    });
  }

  protected async pick(id: number): Promise<void> {
    if (this.picked() === id) {
      this.picked.set(null);
      return;
    }
    this.picked.set(id);
    this.changes.set([]);
    try {
      const writes = await this.impact()(id);
      if (this.picked() === id) this.changes.set(writes);
    } catch {
      // No list of changes: the actions still work.
    }
  }

  protected restore(r: RewindRow): void {
    this.chosen.emit({ kind: 'restore', messageId: r.id, text: r.text });
  }

  protected summarize(kind: 'summarize_from' | 'summarize_upto', r: RewindRow): void {
    this.chosen.emit({ kind, messageId: r.id, note: this.note().trim() });
  }

  protected firstLine(text: string): string {
    return text.split('\n')[0] || '…';
  }

  protected when(at: number): string {
    try {
      return new Intl.DateTimeFormat('en-GB', {
        day: '2-digit',
        month: 'short',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
        timeZone: this.timeZone(),
      }).format(at);
    } catch {
      return '';
    }
  }
}
