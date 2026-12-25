import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  model,
  output,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { QueueItem, QueueSnapshot } from '../../../api/assistant-events';
import { ChatSession } from './chat-session';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

export const MAX_QUEUE = 10;

/** The line under a queued row, by its state (spec 9.6, C-QUEUE-*). */
export function queueRowNote(item: QueueItem, hold: QueueSnapshot['hold']): string | null {
  switch (item.state) {
    case 'waiting_other_chat':
      // the row links to that chat (CHAT-QUEUE-14)
      return COPY['C-QUEUE-3'];
    case 'waiting_edit':
      return COPY['C-QUEUE-editing'];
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
  imports: [RouterLink, TranslatePipe],
  selector: 'app-queue-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (items().length) {
      <section class="queue" [attr.aria-label]="'Queued messages' | t">
        <header class="head">
          <span class="title"
            >{{ queuedWord }} <span class="num">{{ items().length }}</span></span
          >
          <span class="hint">{{ hint }}</span>
        </header>
        <ol class="rows">
          @for (q of items(); track q.id) {
            <li class="row" [attr.data-state]="q.state" [attr.data-id]="q.id">
              @if (editingId() === q.id) {
                <label class="visually-hidden" [for]="'q-edit-' + q.id">{{
                  'Edit queued message' | t
                }}</label>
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
                  <button type="button" class="ghost" (click)="save(q)">{{ 'Save' | t }}</button>
                  <button type="button" class="ghost" (click)="cancel(q)">
                    {{ 'Cancel' | t }}
                  </button>
                </div>
              } @else {
                <p
                  class="text"
                  dir="auto"
                  [id]="'q-text-' + q.id"
                  [class.clamped]="isLong(q) && !open().has(q.id)"
                >
                  {{ q.text || ('(attachments only)' | t) }}
                </p>
                @if (isLong(q)) {
                  <button
                    type="button"
                    class="ghost more"
                    [attr.aria-expanded]="open().has(q.id)"
                    [attr.aria-controls]="'q-text-' + q.id"
                    (click)="toggleOpen(q.id)"
                  >
                    {{ open().has(q.id) ? ('Show less' | t) : ('Show all' | t) }}
                  </button>
                }
                @if (note(q); as n) {
                  <p class="note">
                    {{ n }}
                    @if (q.state === 'waiting_other_chat' && q.otherConversation; as other) {
                      <a class="other" dir="auto" [routerLink]="['/assistant', other.id]">{{
                        other.title || ('Your other chat' | t)
                      }}</a>
                    }
                  </p>
                }
                <div class="acts">
                  <button
                    type="button"
                    class="ghost edit-btn"
                    [attr.aria-label]="'Edit queued message {n}' | t: { n: $index + 1 }"
                    (click)="startEdit(q)"
                  >
                    {{ 'Edit' | t }}
                  </button>
                  <button
                    type="button"
                    class="ghost"
                    [attr.aria-label]="'Remove queued message {n}' | t: { n: $index + 1 }"
                    (click)="remove(q)"
                  >
                    {{ 'Remove' | t }}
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
      font-size: var(--text-sm);
      line-height: 1.45;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      min-width: 0;
    }
    .text.clamped {
      display: -webkit-box;
      -webkit-line-clamp: 3;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .more {
      grid-column: 1;
      justify-self: start;
      padding: 0;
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
        font-size: var(--text-lg);
      }
    }
  `,
})
export class QueuePanel {
  private readonly session = inject(ChatSession);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  /** The queued row open for editing; the view sets it for Up (CHAT-QUEUE-5). */
  readonly editingId = model<string | null>(null);
  readonly queue = input.required<QueueSnapshot>();
  /** A row edit closed: focus goes back to the composer (CHAT-A11Y-4). */
  readonly focusComposer = output<void>();

  protected readonly queuedWord = COPY['C-QUEUE-1'];
  protected readonly hint = COPY['C-QUEUE-2'];
  protected readonly sendNow = COPY['C-QUEUE-4-button'];
  protected readonly limit = COPY['C-QUEUE-6'];
  protected readonly draft = signal('');
  /** The edited row followed from its local id to its server id. */
  private rekeyed = false;
  protected readonly items = computed(() => this.queue().items);
  protected readonly held = computed(
    () => this.queue().hold !== null && this.items().some((q) => q.state === 'held'),
  );
  protected readonly full = computed(() => this.items().length >= MAX_QUEUE);
  /** Rows shown in full (Show all). */
  protected readonly open = signal<ReadonlySet<string>>(new Set());
  /** The text the edited row had when the edit opened. */
  private original = '';

  constructor() {
    effect(() => {
      const id = this.editingId();
      if (!id) return;
      untracked(() => {
        const item = this.items().find((q) => q.id === id);
        if (this.rekeyed) {
          // The same row under its server id: keep what the person typed.
          this.rekeyed = false;
        } else {
          this.original = item?.text ?? '';
          this.draft.set(this.original);
        }
        // The row waits on the server while it is edited (CHAT-QUEUE-2).
        void this.session.holdQueueItem(id);
        this.focusSoon(`#q-edit-${CSS.escape(id)}`, true);
      });
    });
    // The row started (or left) while it was open: the edit is not lost.
    effect(() => {
      const items = this.items();
      untracked(() => {
        const id = this.editingId();
        if (!id || items.some((q) => q.id === id)) return;
        // A local row the server has now confirmed: follow it to its server id.
        const sent = id.startsWith('local:') ? id.slice('local:'.length) : undefined;
        const same = sent ? items.find((q) => q.clientMessageId === sent) : undefined;
        if (same) {
          this.rekeyed = true;
          this.editingId.set(same.id);
          return;
        }
        this.editingId.set(null);
        const text = this.draft().trim();
        if (text && text !== this.original.trim())
          this.session.handBack(text, COPY['C-QUEUE-started-while-editing']);
        this.focusComposer.emit();
      });
    });
  }

  protected isLong(q: QueueItem): boolean {
    return q.text.length > 160 || q.text.split(/\r?\n/).length > 3;
  }

  protected toggleOpen(id: string): void {
    const next = new Set(this.open());
    if (next.has(id)) next.delete(id);
    else next.add(id);
    this.open.set(next);
  }

  /** Focus an element of this panel after the next render. */
  private focusSoon(selector: string, toEnd = false, orElseComposer = false): void {
    afterNextRender(
      () => {
        const el = this.host.nativeElement.querySelector<HTMLElement>(selector);
        if (!el) {
          if (orElseComposer) this.focusComposer.emit();
          return;
        }
        el.focus();
        if (toEnd && el instanceof HTMLTextAreaElement)
          el.setSelectionRange(el.value.length, el.value.length);
      },
      { injector: this.injector },
    );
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
    this.focusComposer.emit();
    if (!text) {
      await this.session.removeQueueItem(q.id);
      return;
    }
    // Saving clears the server's hold, so the row can start (CHAT-QUEUE-2).
    await this.session.editQueueItem(q.id, text);
  }

  cancel(q: QueueItem): void {
    this.editingId.set(null);
    void this.session.releaseQueueItem(q.id);
    this.focusComposer.emit();
  }

  /** Remove a row; focus moves to the next row's Edit, else the previous, else the composer. */
  async remove(q: QueueItem): Promise<void> {
    const items = this.items();
    const i = items.findIndex((x) => x.id === q.id);
    const target = items[i + 1] ?? items[i - 1] ?? null;
    if (this.editingId() === q.id) this.editingId.set(null);
    const p = this.session.removeQueueItem(q.id);
    if (target) {
      // Rows renumber after a removal: find the target by its id, not its label.
      this.focusSoon(`li[data-id="${CSS.escape(target.id)}"] button.edit-btn`, false, true);
    } else {
      this.focusComposer.emit();
    }
    await p;
  }

  async release(): Promise<void> {
    await this.session.releaseQueue();
  }

  /** Enter saves with a hardware keyboard; on a touch keyboard it is a newline, as in the composer (CHAT-PHONE-6). */
  protected onEditKey(e: KeyboardEvent, q: QueueItem): void {
    if (e.isComposing || e.keyCode === 229) return;
    const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey || (!e.shiftKey && !touch))) {
      e.preventDefault();
      void this.save(q);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      this.cancel(q);
    }
  }
}
