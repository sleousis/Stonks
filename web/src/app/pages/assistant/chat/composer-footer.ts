import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';

import type { ChatMode } from '../../../api/assistant-events';
import { COPY } from '../shell/copy';

export const MODE_ORDER: readonly ChatMode[] = ['ask', 'auto', 'research'];

/** Why a mode cannot be picked now, or null when it can. */
export type ModeLocks = Readonly<Partial<Record<ChatMode, string | null>>>;

export function modeLabel(m: ChatMode): string {
  return m === 'ask' ? COPY['C-MODE-1'] : m === 'auto' ? COPY['C-MODE-2'] : COPY['C-MODE-3'];
}

/**
 * The next mode in the cycle ask, auto, research, skipping locked steps
 * (spec 5.5). Null when no other mode can be picked.
 */
export function nextMode(now: ChatMode, locks: ModeLocks): ChatMode | null {
  const i = MODE_ORDER.indexOf(now);
  for (let k = 1; k < MODE_ORDER.length; k++) {
    const m = MODE_ORDER[(i + k) % MODE_ORDER.length];
    if (!locks[m]) return m;
  }
  return null;
}

/**
 * The row under the message box (spec 5.6): the mode pill, then "? for
 * shortcuts" on a fine pointer. Under 480 px the pill stays and a More
 * button holds the model, Show all steps, History and Shortcuts, so a phone
 * reaches every key action by touch and the bar keeps room for Send.
 */
@Component({
  selector: 'app-composer-footer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="foot">
      <button
        type="button"
        class="pill mode"
        [attr.data-mode]="mode()"
        [attr.aria-label]="modeName + ': ' + label()"
        [attr.aria-describedby]="lockNote() ? id + '-lock' : null"
        (click)="cycle.emit()"
      >
        @if (mode() === 'auto') {
          <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
            <path
              d="M3 4l4 4-4 4M8.5 4l4 4-4 4"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
        } @else {
          <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
            <path
              d="M5 3.5v9M11 3.5v9"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
            />
          </svg>
        }
        <span>{{ label() }}</span>
      </button>
      <span class="spacer"></span>
      <button type="button" class="hint fine" (click)="shortcuts.emit()">{{ keysHint }}</button>
      <div class="more-wrap">
        <button
          type="button"
          class="pill more"
          [attr.aria-expanded]="moreOpen()"
          [attr.aria-controls]="id + '-more'"
          (click)="moreOpen.set(!moreOpen())"
        >
          {{ moreWord }}
        </button>
        @if (moreOpen()) {
          <ul class="menu" [id]="id + '-more'">
            <li class="expand-item">
              <button
                type="button"
                class="item expand-item"
                [attr.aria-pressed]="expanded()"
                (click)="close(); expand.emit()"
              >
                {{ expanded() ? expandWords[1] : expandWords[0] }}
              </button>
            </li>
            <li>
              <button type="button" class="item" (click)="close(); model.emit()">
                {{ modelWord }}
              </button>
            </li>
            <li>
              <button
                type="button"
                class="item"
                role="switch"
                [attr.aria-checked]="verbose()"
                (click)="verboseToggle.emit()"
              >
                {{ verboseWord }}
              </button>
            </li>
            <li>
              <button type="button" class="item" (click)="close(); history.emit()">
                {{ historyWord }}
              </button>
            </li>
            <li>
              <button type="button" class="item" (click)="close(); shortcuts.emit()">
                {{ shortcutsWord }}
              </button>
            </li>
          </ul>
        }
      </div>
    </div>
    @if (lockNote(); as n) {
      <p class="lock" [id]="id + '-lock'">{{ n }}</p>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .foot {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
      padding: var(--space-1) var(--space-1) 0;
    }
    .spacer {
      flex: 1;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: 28px;
      padding: 0 var(--space-2);
      border: 1px solid transparent;
      border-radius: var(--r-pill);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      white-space: nowrap;
      cursor: pointer;
    }
    .pill:hover {
      border-color: var(--rule);
    }
    .mode[data-mode='auto'] {
      color: var(--accent);
    }
    .hint {
      min-height: 24px;
      padding: 0;
      border: 0;
      background: transparent;
      color: var(--muted);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .hint:hover {
      color: var(--ink-2);
    }
    .pill:focus-visible,
    .hint:focus-visible,
    .item:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .more-wrap {
      position: relative;
      display: none;
    }
    /* Under 480 px the bar has no Expand button: it lives here (CHAT-PHONE-19). */
    @media (min-width: 481px) {
      .expand-item {
        display: none;
      }
    }
    .menu {
      position: absolute;
      right: 0;
      bottom: calc(100% + var(--space-1));
      z-index: 6;
      min-width: 12rem;
      margin: 0;
      padding: var(--space-1) 0;
      border: 1px solid var(--rule-control);
      border-radius: var(--r-sheet);
      background: var(--raise);
      list-style: none;
      box-shadow:
        0 1px 2px rgb(14 17 22 / 6%),
        0 16px 40px -12px rgb(14 17 22 / 22%);
    }
    .item {
      display: block;
      width: 100%;
      min-height: var(--touch-min);
      padding: 0 var(--space-3);
      border: 0;
      background: transparent;
      color: var(--ink);
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .item[aria-checked='true']::after {
      content: '';
      display: inline-block;
      width: 6px;
      height: 6px;
      margin-left: var(--space-2);
      border-radius: 50%;
      background: var(--accent);
      vertical-align: middle;
    }
    .lock {
      margin: var(--space-1) var(--space-1) 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    @media (pointer: coarse) {
      .pill {
        min-height: var(--touch-min);
      }
      .fine {
        display: none;
      }
    }
    @media (max-width: 480px) {
      .fine {
        display: none;
      }
      .more-wrap {
        display: block;
      }
    }
  `,
})
export class ComposerFooter {
  readonly mode = input<ChatMode>('ask');
  readonly locks = input<ModeLocks>({});
  readonly verbose = input(false);
  /** A locked pick was tried: its reason shows inline (C-ENV-4, C-ENV-6). */
  readonly lockNote = input<string | null>(null);
  readonly cycle = output<void>();
  readonly history = output<void>();
  readonly shortcuts = output<void>();
  readonly verboseToggle = output<void>();
  /** Open the model list (also on the bar and in the slash palette). */
  readonly model = output<void>();
  /** Whether the message box is expanded (the Expand item shows under 480 px). */
  readonly expanded = input(false);
  readonly expand = output<void>();

  protected readonly id = `foot-${Math.random().toString(36).slice(2, 8)}`;
  protected readonly label = computed(() => modeLabel(this.mode()));
  protected readonly modeName = COPY['C-MODE-label'];
  protected readonly keysHint = COPY['C-KEY-1'];
  protected readonly moreWord = COPY['C-FOOT-more'];
  protected readonly verboseWord = COPY['C-FOOT-verbose'];
  protected readonly historyWord = COPY['C-FOOT-history'];
  protected readonly modelWord = COPY['C-FOOT-model'];
  protected readonly expandWords = COPY['C-EXPAND-1'];
  protected readonly shortcutsWord = COPY['C-FOOT-shortcuts'];
  protected readonly moreOpen = signal(false);

  close(): void {
    this.moreOpen.set(false);
  }
}
