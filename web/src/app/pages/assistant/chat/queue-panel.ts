import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  model,
  signal,
  untracked,
} from '@angular/core';

import type { QueueItem, QueueSnapshot } from '../../../api/assistant-events';
import { ANNOUNCER } from '../contracts';
import { ChatSession } from './chat-session';
import { COPY } from './copy';

export const MAX_QUEUE = 10;

/** The line under a queued row, by its state (spec 9.6, C-QUEUE-*). */
export function queueRowNote(item: QueueItem, hold: QueueSnapshot['hold']): string | null {
  switch (item.state) {
    case 'waiting_other_chat':
      return item.otherConversation
        ? `${COPY['C-QUEUE-3']} (${item.otherConversation.title})`
        : COPY['C-QUEUE-3'];
    case 'waiting_edit':
      return COPY['C-QUEUE-5'];
    case 'held':
      return hold === 'stopped' || hold === 'error'
        ? COPY['C-QUEUE-4-stopped']
        : COPY['C-QUEUE-4-card'];
    default:
      return null;
  }
}

/**
 * Queued messages above the composer (CHAT-QUEUE-1 to CHAT-QUEUE-16): visible
 * rows in order, each editable and removable, a hint that Escape returns them,
 * Send now for a held queue, and the 10-row limit said plainly.
 */
@Component({
  selector: 'app-queue-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (items().length) {
      <section class="queue" aria-label="Queued messages">
        <header class="head">
          <span class="title"
            >{{ queuedWord }} <span class="num">{{ items().length }}</span></span
          >
          <span class="hint">{{ hint }}</span>
        </header>
        <ol class="rows">
          @for (q of items(); track q.id) {
            <li class="row" [attr.data-state]="q.state">
              @if (editingId() === q.id) {
                <label class="visually-hidden" [for]="'q-edit-' + q.id">Edit queued message</label>
                <textarea
                  class="edit"
                  [id]="'q-edit-' + q.id"
                  dir="auto"
                  rows="2"
                  [value]="draft()"
                  (input)="draft.set($any($event.target).value)"
                  (keydown)="onEditKey($event, q)"
                ></textarea>
                <div class="acts">
                  <button type="button" class="ghost" (click)="save(q)">Save</button>
                  <button type="button" class="ghost" (click)="editingId.set(null)">Cancel</button>
                </div>
              } @else {
                <p class="text" dir="auto">{{ q.text || '(attachments only)' }}</p>
                @if (note(q); as n) {
                  <p class="note">{{ n }}</p>
                }
                <div class="acts">
                  <button
                    type="button"
                    class="ghost"
                    [attr.aria-label]="'Edit queued message ' + ($index + 1)"
                    (click)="startEdit(q)"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    class="ghost"
                    [attr.aria-label]="'Remove queued message ' + ($index + 1)"
                    (click)="remove(q)"
                  >
                    Remove
                  </button>
                </div>
              }
            </li>
          }
        </ol>
        @if (held()) {
          <button type="button" class="send-now" (click)="release()">{{ sendNow }}</button>
        }
        @if (full()) {
          <p class="note">{{ limit }}</p>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .queue {
      margin-bottom: var(--space-2);
      padding: var(--space-2) var(--space-3);
      border: 1px dashed var(--rule-control);
      border-radius: var(--r-sheet);
      background: var(--sunk);
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-3);
      font-size: var(--text-xs);
    }
    .title {
      font-weight: var(--weight-label);
    }
    .hint,
    .note {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .num {
      font-family: var(--font-mono);
    }
    .rows {
      margin: var(--space-1) 0 0;
      padding: 0;
      list-style: none;
      max-height: 30vh;
      overflow-y: auto;
    }
    .row {
      display: grid;
      grid-template-columns: 1fr auto;
      align-items: center;
      gap: 0 var(--space-2);
      padding: var(--space-1) 0;
      border-top: 1px solid var(--rule);
    }
    .text {
      margin: 0;
      overflow: hidden;
      font-size: var(--text-sm);
      text-overflow: ellipsis;
      white-space: nowrap;
      min-width: 0;
    }
    .note {
      grid-column: 1;
      margin: 0;
    }
    .acts {
      display: flex;
      grid-column: 2;
      grid-row: 1 / span 2;
    }
    .edit {
      width: 100%;
      min-height: 3rem;
      padding: var(--space-2);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      resize: vertical;
    }
    .ghost,
    .send-now {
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
    .send-now {
      margin-top: var(--space-1);
      border: 1px solid var(--rule);
      background: var(--raise);
      color: var(--ink);
    }
    .ghost:hover {
      background: var(--hover);
      color: var(--ink);
    }
    .ghost:focus-visible,
    .send-now:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .ghost,
      .send-now {
        min-height: var(--touch-min);
        min-width: var(--touch-min);
      }
      .edit {
        font-size: 16px;
      }
    }
  `,
})
export class QueuePanel {
  private readonly session = inject(ChatSession);
  private readonly announcer = inject(ANNOUNCER);
  /** The queued row open for editing; the view sets it for Up (CHAT-QUEUE-5). */
  readonly editingId = model<string | null>(null);
  readonly queue = input.required<QueueSnapshot>();

  protected readonly queuedWord = COPY['C-QUEUE-1'];
  protected readonly hint = COPY['C-QUEUE-2'];
  protected readonly sendNow = COPY['C-QUEUE-4-button'];
  protected readonly limit = COPY['C-QUEUE-6'];
  protected readonly draft = signal('');
  protected readonly items = computed(() => this.queue().items);
  protected readonly held = computed(
    () => this.queue().hold !== null && this.items().some((q) => q.state === 'held'),
  );
  protected readonly full = computed(() => this.items().length >= MAX_QUEUE);

  constructor() {
    effect(() => {
      const id = this.editingId();
      if (!id) return;
      const item = untracked(() => this.items().find((q) => q.id === id));
      untracked(() => this.draft.set(item?.text ?? ''));
    });
  }

  protected note(q: QueueItem): string | null {
    return queueRowNote(q, this.queue().hold);
  }

  startEdit(q: QueueItem): void {
    this.editingId.set(q.id);
  }

  /** Open the last row for editing (Up in an empty composer). */
  editLast(): void {
    const last = this.items().at(-1);
    if (last) this.editingId.set(last.id);
  }

  async save(q: QueueItem): Promise<void> {
    const text = this.draft().trim();
    this.editingId.set(null);
    if (!text) {
      await this.remove(q);
      return;
    }
    await this.session.editQueueItem(q.id, text);
  }

  async remove(q: QueueItem): Promise<void> {
    if (this.editingId() === q.id) this.editingId.set(null);
    await this.session.removeQueueItem(q.id);
    this.announcer.announce(COPY['C-A11Y-20']);
  }

  async release(): Promise<void> {
    await this.session.releaseQueue();
  }

  protected onEditKey(e: KeyboardEvent, q: QueueItem): void {
    if (e.isComposing) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void this.save(q);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      this.editingId.set(null);
    }
  }
}
