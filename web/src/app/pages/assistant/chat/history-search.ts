import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { ANNOUNCER } from '../contracts';
import { COPY, copy } from '../shell/copy';
import { isMac } from '../shell/shortcuts';
import { LIST_STYLES } from './command-palette';
import { chatChord, isComposing } from './composer-keys';
import { type PromptEntry, searchHistory } from './prompt-history';
import { personZone, wordsLocale } from '../../../core/format/format';

/** How many matches the list shows at most. */
export const HISTORY_ROWS = 50;

/**
 * Search what you asked (Ctrl+R in Claude Code; Alt+R here, Ctrl+R on a
 * Mac). A combobox over your sent prompts, in this chat or all chats.
 * Enter or Tab puts the match in the message box, Ctrl+Enter sends it, Esc
 * goes back to the box with nothing changed (spec 5.7).
 */
@Component({
  selector: 'app-history-search',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="pop panel">
      <div class="head">
        <label class="visually-hidden" [for]="id + '-q'">{{ title }}</label>
        <input
          #q
          class="input q"
          [id]="id + '-q'"
          type="text"
          role="combobox"
          autocomplete="off"
          aria-autocomplete="list"
          [attr.aria-expanded]="true"
          [attr.aria-controls]="id + '-list'"
          [attr.aria-activedescendant]="results().length ? id + '-opt-' + active() : null"
          [placeholder]="title"
          [value]="query()"
          (input)="onInput($event)"
          (keydown)="onKey($event)"
        />
        <div class="scope" role="radiogroup" [attr.aria-label]="title">
          @for (s of scopes; track s.id) {
            <button
              type="button"
              role="radio"
              class="scope-btn"
              [attr.aria-checked]="scope() === s.id"
              (click)="setScope(s.id)"
            >
              {{ s.label }}
            </button>
          }
        </div>
      </div>
      @if (results().length) {
        <div class="rows" role="listbox" [id]="id + '-list'" [attr.aria-label]="title">
          @for (r of results(); track $index) {
            <!-- Options take virtual focus: the text box moves through them with aria-activedescendant. -->
            <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
            <div
              class="opt two"
              role="option"
              [id]="id + '-opt-' + $index"
              [attr.aria-selected]="$index === active()"
              (pointerdown)="$event.preventDefault()"
              (pointerenter)="active.set($index)"
              (click)="choose.emit(r.text)"
            >
              <span class="line">{{ firstLine(r.text) }}</span>
              <span class="sub">
                @if (r.title) {
                  {{ r.title }} ·
                }
                <time class="num">{{ when(r.sentAt) }}</time>
              </span>
            </div>
          }
        </div>
      } @else {
        <p class="empty" [id]="id + '-list'">{{ none }}</p>
      }
    </div>
  `,
  styles: [
    LIST_STYLES,
    `
      .panel {
        display: flex;
        flex-direction: column;
        padding: 0;
        overflow: hidden;
      }
      .head {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--space-2);
        padding: var(--space-2);
        border-bottom: 1px solid var(--rule);
      }
      .q {
        flex: 1 1 12rem;
        min-width: 0;
      }
      .scope {
        display: inline-flex;
        border: 1px solid var(--rule-control);
        border-radius: var(--r-pill);
      }
      .scope-btn {
        min-height: 32px;
        padding: 0 var(--space-3);
        border: 0;
        border-radius: var(--r-pill);
        background: transparent;
        color: var(--ink-2);
        font: inherit;
        font-size: var(--text-xs);
        cursor: pointer;
      }
      .scope-btn[aria-checked='true'] {
        background: var(--ink);
        color: var(--bg);
      }
      .scope-btn:focus-visible {
        outline: 2px solid var(--accent);
        outline-offset: 2px;
      }
      .rows {
        overflow-y: auto;
        padding: var(--space-1) 0;
      }
      .two {
        grid-template-columns: 1fr;
        gap: 2px;
      }
      .line {
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .sub {
        color: var(--muted);
        font-size: var(--text-xs);
      }
      .num {
        font-family: var(--font-mono);
        font-variant-numeric: tabular-nums;
      }
      @media (pointer: coarse) {
        .scope-btn {
          min-height: var(--touch-min);
        }
      }
    `,
  ],
})
export class HistorySearch {
  readonly entries = input<readonly PromptEntry[]>([]);
  readonly conversationId = input<string | null>(null);
  readonly initialQuery = input('');
  readonly timeZone = input(personZone());
  readonly choose = output<string>();
  readonly sendNow = output<string>();
  readonly closed = output<void>();

  private readonly announcer = inject(ANNOUNCER);
  private readonly box = viewChild<ElementRef<HTMLInputElement>>('q');
  protected readonly id = `hist-${Math.random().toString(36).slice(2, 8)}`;
  protected readonly title = COPY['C-HIST-1'];
  protected readonly none = COPY['C-HIST-3'];
  protected readonly scopes = [
    { id: 'chat' as const, label: COPY['C-HIST-2'][0] },
    { id: 'all' as const, label: COPY['C-HIST-2'][1] },
  ];
  private readonly mac = isMac();

  protected readonly query = signal('');
  protected readonly scope = signal<'chat' | 'all'>('all');
  protected readonly active = signal(0);
  protected readonly results = computed(() =>
    searchHistory(this.entries(), this.query(), this.scope(), this.conversationId()).slice(
      0,
      HISTORY_ROWS,
    ),
  );

  constructor() {
    afterNextRender(() => {
      this.query.set(this.initialQuery());
      this.box()?.nativeElement.focus();
    });
  }

  protected onInput(e: Event): void {
    this.query.set((e.target as HTMLInputElement).value);
    this.active.set(0);
    this.announcer.announce(copy.histCount(this.results().length));
  }

  protected setScope(s: 'chat' | 'all'): void {
    this.scope.set(s);
    this.active.set(0);
    this.box()?.nativeElement.focus();
  }

  protected onKey(e: KeyboardEvent): void {
    if (isComposing(e)) return;
    const n = this.results().length;
    const pick = this.results()[this.active()]?.text;
    const ctx = {
      key: e.key,
      code: e.code,
      shiftKey: e.shiftKey,
      ctrlKey: e.ctrlKey,
      metaKey: e.metaKey,
      altKey: e.altKey,
      composing: false,
      touchKeyboard: false,
      inComposer: true,
      composerEmpty: false,
      sheetOpen: false,
      editing: false,
      queueCount: 0,
      running: false,
      mac: this.mac,
    };
    // Ctrl+S in Claude Code: here the chat chord for S cycles the scope.
    if (chatChord(ctx, 's')) {
      e.preventDefault();
      this.setScope(this.scope() === 'chat' ? 'all' : 'chat');
      return;
    }
    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault();
        if (n) this.active.set((this.active() + 1) % n);
        return;
      case 'ArrowUp':
        e.preventDefault();
        if (n) this.active.set((this.active() - 1 + n) % n);
        return;
      case 'Escape':
        e.preventDefault();
        e.stopPropagation();
        this.closed.emit();
        return;
      case 'Tab':
        if (e.shiftKey || !pick) return;
        e.preventDefault();
        this.choose.emit(pick);
        return;
      case 'Enter':
        e.preventDefault();
        if (!pick) return;
        if (e.ctrlKey || e.metaKey) this.sendNow.emit(pick);
        else this.choose.emit(pick);
        return;
    }
  }

  protected firstLine(text: string): string {
    return text.split('\n')[0];
  }

  protected when(at: number): string {
    try {
      return new Intl.DateTimeFormat(wordsLocale(), {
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
