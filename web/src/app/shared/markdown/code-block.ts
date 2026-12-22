import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  signal,
} from '@angular/core';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ANNOUNCER } from '../../pages/assistant/contracts';
import { copyText } from '../ui/copy-button';
import { highlight } from './highlight';
import { sanitize } from './sanitize';

type IdleWindow = typeof globalThis & {
  requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
  cancelIdleCallback?: (id: number) => void;
};

/** Run once the browser is idle (setTimeout where requestIdleCallback is missing). */
export function whenIdle(cb: () => void): () => void {
  const w = globalThis as IdleWindow;
  if (w.requestIdleCallback) {
    const id = w.requestIdleCallback(cb, { timeout: 500 });
    return () => w.cancelIdleCallback?.(id);
  }
  const id = setTimeout(cb, 0);
  return () => clearTimeout(id);
}

/**
 * A fenced code block in an answer (CHAT-MSG-2, CHAT-MSG-4, CHAT-PHONE-2,
 * CHAT-A11Y-9). Plain text first; once the fence closes it is highlighted
 * when the browser is idle. Copy stays disabled until the fence closes.
 * The body scrolls sideways inside itself and is a focusable, named group:
 * not a region, since two code blocks of one language would be two landmarks
 * with one name (axe landmark-unique).
 */
@Component({
  selector: 'app-code-block',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="head">
      <span class="lang">{{ label() }}</span>
      <button
        type="button"
        class="copy"
        [disabled]="!closed()"
        [attr.aria-label]="copied() ? ('Copied' | t) : ('Copy code' | t)"
        (click)="copy()"
      >
        {{ copied() ? ('Copied' | t) : ('Copy' | t) }}
      </button>
    </div>
    <pre
      class="body"
      tabindex="0"
      role="group"
      dir="ltr"
      [attr.aria-label]="'Code, {language}' | t: { language: label() }"
    ><code [class]="codeClass()">@if (highlighted(); as html) {<span [innerHTML]="html"></span>} @else {<span>{{ text() }}</span>}</code></pre>
  `,
  styles: `
    :host {
      display: block;
      margin: var(--space-3) 0;
      border-radius: 6px;
      background: var(--sunk);
      min-width: 0;
      max-width: 100%;
    }
    .head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      padding: var(--space-1) var(--space-1) 0 var(--space-3);
    }
    .lang {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .copy {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .copy:hover:not(:disabled) {
      background: var(--hover);
      color: var(--ink);
    }
    .copy:disabled {
      opacity: 0.5;
      cursor: default;
    }
    .copy:focus-visible,
    .body:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .copy {
        min-height: var(--touch-min);
      }
    }
    .body {
      margin: 0;
      padding: var(--space-2) var(--space-3) var(--space-3);
      overflow-x: auto;
      font-family: var(--font-mono);
      font-size: var(--text-compact);
      line-height: 1.55;
      color: var(--ink);
      white-space: pre;
      tab-size: 2;
    }
    /* Syntax colours: cobalt keywords, gain strings, violet literals, muted comments (spec 9.12). */
    .body :is(.hljs-keyword, .hljs-built_in, .hljs-selector-tag, .hljs-section) {
      color: var(--accent);
    }
    .body :is(.hljs-string, .hljs-attr, .hljs-symbol, .hljs-template-tag) {
      color: var(--up);
    }
    .body :is(.hljs-number, .hljs-literal, .hljs-type, .hljs-title) {
      color: var(--chart-violet);
    }
    .body :is(.hljs-comment, .hljs-quote, .hljs-meta) {
      color: var(--muted);
    }
  `,
})
export class CodeBlock {
  /**
   * The fence's language, as written ("python", "json"). Not named `lang`:
   * that is the HTML attribute for a human language, and "json" there fails
   * axe valid-lang (CHAT-A11Y-7).
   */
  readonly language = input('');
  readonly text = input.required<string>();
  readonly closed = input(true);

  private readonly announcer = inject(ANNOUNCER);
  protected readonly copied = signal(false);
  protected readonly highlighted = signal<string | null>(null);
  protected readonly label = computed(() => this.language().trim() || 'text');
  protected readonly codeClass = computed(() =>
    this.language() ? `language-${this.language().replace(/[^\w-]/g, '')}` : '',
  );
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    let cancel: (() => void) | null = null;
    effect(() => {
      const closed = this.closed();
      const text = this.text();
      const lang = this.language();
      cancel?.();
      this.highlighted.set(null);
      if (!closed) return;
      cancel = whenIdle(() => {
        const html = highlight(text, lang);
        this.highlighted.set(html === null ? null : sanitize(html));
      });
    });
    inject(DestroyRef).onDestroy(() => {
      cancel?.();
      if (this.timer) clearTimeout(this.timer);
    });
  }

  protected async copy(): Promise<void> {
    if (!this.closed()) return;
    if (!(await copyText(this.text()))) return;
    this.copied.set(true);
    this.announcer.announce(t('Copied'));
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.copied.set(false), 2000);
  }
}
