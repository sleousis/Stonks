import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';

import { AssistantConversationsService } from '../../../api/assistant-conversations.service';
import type { SharedChatView, SharedMessageView } from '../../../api/generated/types.gen';
import { formatDateTime } from '../../../core/format/format';
import { ApiError, errorMessage } from '../../../core/http/api-error';
import { activeLanguage } from '../../../core/i18n/language';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { MarkdownView } from '../../../shared/markdown/markdown-view';
import { PageHeader } from '../../../shared/ui/page-header';
import { answerLang } from '../chat/answer-lang';
import { toolWords } from '../shell/trace-sheet';

/** The tool names a message used, in words. */
export function usedTools(m: SharedMessageView): string {
  return (m.toolCalls ?? []).map((c) => toolWords(c.name)).join(', ');
}

/** Masked tool arguments, or null when the owner hid tool details. */
export function toolArgs(m: SharedMessageView): string | null {
  const shown = (m.toolCalls ?? []).filter((c) => c.arguments != null);
  if (!shown.length) return null;
  return shown.map((c) => `${c.name} ${JSON.stringify(c.arguments, null, 2)}`).join('\n\n');
}

/**
 * A chat someone shared with a read-only link (CHAT-LIST-9): the chat as it
 * was when they made the link, with account numbers masked. Tool details
 * show only when they included them. Nothing here can send or change.
 */
@Component({
  selector: 'app-shared-chat-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PageHeader, MarkdownView],
  template: `
    @if (chat(); as c) {
      <app-page-header
        [title]="c.title || ('Shared chat' | t)"
        backPath="/assistant"
        [backLabel]="'Assistant' | t"
        [description]="standfirst()"
      />
      <!-- Not an ol: a list in an answer would take the browser's nested list style. -->
      <div class="transcript" role="list" [attr.aria-label]="'Messages' | t">
        @for (m of c.messages; track $index) {
          <div class="msg" role="listitem" [attr.data-role]="m.role">
            <span class="visually-hidden">{{ who(m) }}</span>
            @if (m.role === 'tool') {
              <details class="tool">
                <summary>
                  {{ 'What {tool} returned' | t: { tool: tool(m.toolName ?? '') } }}
                </summary>
                <pre class="tool-data">{{ m.content }}</pre>
              </details>
            } @else {
              @if (m.content.trim()) {
                @if (m.role === 'assistant') {
                  <app-markdown
                    class="text"
                    dir="auto"
                    [markdown]="m.content"
                    [attr.lang]="langOf(m)"
                  />
                } @else {
                  <p class="text" dir="auto">{{ m.content }}</p>
                }
              }
              @if (usedTools(m); as used) {
                <p class="used">{{ 'Used: {tools}' | t: { tools: used } }}</p>
              }
              @if (toolArgs(m); as args) {
                <details class="tool">
                  <summary>{{ 'What it asked for' | t }}</summary>
                  <pre class="tool-data">{{ args }}</pre>
                </details>
              }
            }
          </div>
        }
      </div>
    } @else if (gone()) {
      <app-page-header
        [title]="'Shared chat' | t"
        backPath="/assistant"
        [backLabel]="'Assistant' | t"
        [description]="'This link no longer works. Ask the person who shared it for a new one.' | t"
      />
    } @else {
      <app-page-header
        [title]="'Shared chat' | t"
        backPath="/assistant"
        [backLabel]="'Assistant' | t"
        [description]="'A chat someone shared with you, read only.' | t"
      />
      @if (failed(); as why) {
        <div class="callout" data-tone="loss" role="alert">
          <p>{{ why }}</p>
          <button type="button" class="btn btn-compact" (click)="load()">
            {{ 'Retry' | t }}
          </button>
        </div>
      } @else {
        <p class="loading" role="status">{{ 'Opening the shared chat' | t }}</p>
      }
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .transcript {
      display: grid;
      gap: var(--space-5);
      max-width: var(--measure);
    }
    .msg {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    .msg[data-role='user'] {
      justify-self: end;
      max-width: min(100%, 56ch);
      padding: var(--space-3) var(--space-4);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
    }
    .msg[data-role='user'] .text {
      margin: 0;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .used,
    .loading,
    summary {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .used {
      margin: 0;
    }
    summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      width: fit-content;
      min-height: var(--touch-min);
      border-radius: var(--r-ctl);
      cursor: pointer;
    }
    summary::-webkit-details-marker {
      display: none;
    }
    summary::before {
      content: '';
      width: 7px;
      height: 7px;
      border-right: 1.5px solid currentColor;
      border-bottom: 1.5px solid currentColor;
      transform: rotate(-45deg);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    details[open] > summary::before {
      transform: rotate(45deg);
    }
    summary:hover {
      color: var(--ink);
    }
    .tool-data {
      margin: 0;
      padding: var(--space-3);
      overflow-x: auto;
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      font-family: var(--font-mono);
      font-size: var(--text-sm);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
  `,
})
export class SharedChatPage {
  private readonly api = inject(AssistantConversationsService);

  /** The link's token, from the route. */
  readonly token = input.required<string>();

  readonly chat = signal<SharedChatView | null>(null);
  readonly gone = signal(false);
  readonly failed = signal<string | null>(null);

  protected readonly usedTools = usedTools;
  protected readonly toolArgs = toolArgs;
  protected readonly tool = (name: string) => toolWords(name);

  protected readonly standfirst = computed(() => {
    const c = this.chat();
    if (!c) return '';
    const when = t('Read only. Shared {when}. Account numbers are masked.', {
      when: formatDateTime(c.sharedAt),
    });
    return c.showToolData ? when : `${when} ${t('Tool details are hidden.')}`;
  });

  constructor() {
    effect(() => {
      this.token();
      // Another link: nothing of the last chat stays on the page.
      untracked(() => {
        this.chat.set(null);
        void this.load();
      });
    });
  }

  async load(): Promise<void> {
    const token = this.token();
    this.failed.set(null);
    this.gone.set(false);
    try {
      const chat = await this.api.shared(token);
      if (token === this.token()) this.chat.set(chat);
    } catch (err) {
      if (token !== this.token()) return;
      if (err instanceof ApiError && (err.status === 404 || err.status === 422)) {
        this.gone.set(true);
      } else {
        this.failed.set(errorMessage(err));
      }
    }
  }

  /** The answer's own language, when it is not the console's (CHAT-A11Y-20). */
  protected langOf(m: SharedMessageView): string | null {
    return answerLang(m.content, activeLanguage());
  }

  protected who(m: SharedMessageView): string {
    if (m.role === 'user') return t('Message');
    if (m.role === 'tool') return t('Tool result');
    return t('Answer');
  }
}
