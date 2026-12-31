import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';

import {
  AssistantPrefsService,
  MEMORY_MAX,
  type Memory,
} from '../../../api/assistant-prefs.service';
import { BusyButton } from '../../../shared/ui/busy-button';
import { errorMessage } from '../../../core/http/api-error';
import { ToastService } from '../../../core/notify/toast.service';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { COPY } from './copy';

/**
 * Your saved memories in the settings sheet (CHAT-MEM-12): listed, edited in
 * place and deleted. Only you add one (here or with /remember in a chat); the
 * assistant never saves by itself.
 */
@Component({
  selector: 'app-memory-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe],
  template: `
    <section class="memory" aria-labelledby="memory-h">
      <h3 id="memory-h" class="title">{{ copy['C-MEM-6'] }}</h3>
      <p class="about">{{ copy['C-MEM-7'] }}</p>
      @if (items().length) {
        <ul class="list">
          @for (m of items(); track m.id) {
            <li class="item">
              @if (editing() === m.id) {
                <form class="edit" (submit)="$event.preventDefault(); saveEdit(m)">
                  <label class="visually-hidden" [for]="'mem-' + m.id">{{ 'Memory' | t }}</label>
                  <input
                    class="input"
                    [id]="'mem-' + m.id"
                    [attr.maxlength]="max"
                    [value]="draft()"
                    (input)="draft.set($any($event.target).value)"
                    (keydown.escape)="$event.stopPropagation(); editing.set(null)"
                  />
                  <button
                    type="submit"
                    class="btn btn-compact"
                    [disabled]="!draft().trim()"
                    [appBusy]="busy()"
                  >
                    {{ 'Save' | t }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-compact btn-ghost"
                    (click)="editing.set(null)"
                  >
                    {{ 'Cancel' | t }}
                  </button>
                </form>
              } @else {
                <span class="text">{{ m.text }}</span>
                <span class="acts">
                  <button
                    type="button"
                    class="btn btn-compact btn-ghost"
                    [attr.aria-label]="'Edit memory: {text}' | t: { text: m.text }"
                    (click)="startEdit(m)"
                  >
                    {{ 'Edit' | t }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-compact btn-ghost"
                    [attr.aria-label]="'Delete memory: {text}' | t: { text: m.text }"
                    [appBusy]="busy()"
                    (click)="remove(m)"
                  >
                    {{ 'Delete' | t }}
                  </button>
                </span>
              }
            </li>
          }
        </ul>
      } @else if (loaded()) {
        <p class="about">{{ copy['C-MEM-8'] }}</p>
      }
      <form class="edit" (submit)="$event.preventDefault(); add()">
        <label class="visually-hidden" for="mem-new">{{ 'New memory' | t }}</label>
        <input
          id="mem-new"
          class="input"
          [attr.maxlength]="max"
          [placeholder]="'Something every chat should know' | t"
          [value]="fresh()"
          (input)="fresh.set($any($event.target).value)"
        />
        <button
          type="submit"
          class="btn btn-compact"
          [disabled]="!fresh().trim()"
          [appBusy]="busy()"
        >
          {{ 'Remember' | t }}
        </button>
      </form>
    </section>
  `,
  styles: `
    .memory {
      margin-bottom: var(--space-4);
    }
    .title {
      margin: 0 0 var(--space-1);
      font-size: var(--text-md);
    }
    .about {
      margin: 0 0 var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .list {
      margin: 0 0 var(--space-2);
      padding: 0;
      list-style: none;
    }
    .item {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      min-height: var(--row-h);
      padding: var(--space-1) 0;
      border-bottom: 1px solid var(--rule);
    }
    .text {
      flex: 1 1 12rem;
      overflow-wrap: anywhere;
    }
    .acts {
      display: flex;
      gap: var(--space-1);
    }
    .edit {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      width: 100%;
    }
    .edit .input {
      flex: 1 1 12rem;
      min-width: 0;
    }
    @media (pointer: coarse) {
      .btn {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class MemoryList {
  private readonly api = inject(AssistantPrefsService);
  private readonly toasts = inject(ToastService);

  /** Loads when the sheet opens. */
  readonly open = input(false);

  protected readonly copy = COPY;
  protected readonly max = MEMORY_MAX;
  readonly items = signal<Memory[]>([]);
  readonly loaded = signal(false);
  protected readonly editing = signal<string | null>(null);
  protected readonly draft = signal('');
  protected readonly fresh = signal('');
  protected readonly busy = signal(false);

  constructor() {
    effect(() => {
      if (this.open()) untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    try {
      this.items.set(await this.api.memories());
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not load your memory'));
    } finally {
      this.loaded.set(true);
    }
  }

  protected startEdit(m: Memory): void {
    this.draft.set(m.text);
    this.editing.set(m.id);
  }

  async add(): Promise<void> {
    const text = this.fresh().trim();
    if (!text || this.busy()) return;
    await this.run(async () => {
      const m = await this.api.remember(text);
      this.items.update((list) => [...list, m]);
      this.fresh.set('');
      this.toasts.success(COPY['C-MEM-5']);
    }, t('Could not save to memory'));
  }

  async saveEdit(m: Memory): Promise<void> {
    const text = this.draft().trim();
    if (!text || this.busy()) return;
    await this.run(async () => {
      const next = await this.api.editMemory(m.id, text);
      this.items.update((list) => list.map((x) => (x.id === m.id ? next : x)));
      this.editing.set(null);
    }, t('Could not save to memory'));
  }

  async remove(m: Memory): Promise<void> {
    if (this.busy()) return;
    await this.run(async () => {
      await this.api.forget(m.id);
      this.items.update((list) => list.filter((x) => x.id !== m.id));
    }, t('Could not delete the memory'));
  }

  private async run(fn: () => Promise<void>, failed: string): Promise<void> {
    this.busy.set(true);
    try {
      await fn();
    } catch (err) {
      this.toasts.error(errorMessage(err), failed);
    } finally {
      this.busy.set(false);
    }
  }
}
