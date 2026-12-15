import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { CodeBlock } from './code-block';
import { LinkGuard } from './link-guard';
import { MARKDOWN_RENDERER } from './markdown-renderer';
import { MdTable } from './md-table';

/**
 * Renders markdown through the MarkdownRenderer seam: sanitized HTML blocks
 * bound with [innerHTML] (Angular's sanitizer runs second), code blocks and
 * tables as components. Blocks keep their element while text streams.
 * Every link click goes through LinkGuard: an in-app path uses the router
 * and another site opens only after one confirm (CHAT-SAFE-15, CHAT-SAFE-16).
 */
@Component({
  selector: 'app-markdown',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CodeBlock, MdTable],
  hostDirectives: [LinkGuard],
  template: `
    @for (b of blocks(); track b.key; let last = $last) {
      @switch (b.kind) {
        @case ('code') {
          <app-code-block
            [language]="b.code!.lang"
            [text]="b.code!.text"
            [closed]="b.code!.closed"
            [class.open]="last && streaming()"
          />
        }
        @case ('table') {
          <app-md-table [head]="b.table!.head" [rows]="b.table!.rows" [align]="b.table!.align" />
        }
        @default {
          <div class="md-block" [class.open]="last && streaming()" [innerHTML]="b.html"></div>
        }
      }
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .md-block :is(h1, h2, h3, h4, h5, h6) {
      margin: var(--space-4) 0 var(--space-2);
      font-family: var(--font-sans);
      font-size: var(--text-title);
      font-weight: var(--weight-title);
      letter-spacing: var(--tracking-title);
      line-height: 1.25;
    }
    .md-block :is(p, ul, ol, blockquote) {
      margin: 0 0 var(--space-3);
    }
    .md-block :is(ul, ol) {
      padding-left: var(--space-5);
    }
    .md-block li + li {
      margin-top: var(--space-1);
    }
    .md-block blockquote {
      padding: var(--space-2) var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      color: var(--ink-2);
    }
    .md-block :not(pre) > code {
      padding: 0 0.3em;
      border-radius: var(--r-tag);
      background: var(--sunk);
      font-family: var(--font-mono);
      font-size: 0.92em;
    }
    .md-block a {
      color: var(--accent);
      text-underline-offset: 0.18em;
    }
    .md-block .md-domain {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .md-block hr {
      border: 0;
      border-top: 1px solid var(--rule);
    }
    .md-block img {
      max-width: 100%;
      height: auto;
    }
    /* The caret: a 2 px cobalt bar on the open block (CHAT-STREAM-13), still under reduced motion. */
    div.open > :last-child::after,
    div.open:empty::after {
      content: '';
      display: inline-block;
      width: 2px;
      height: 1em;
      margin-left: 2px;
      vertical-align: -0.15em;
      background: var(--accent);
      animation: caret 1s steps(1) infinite;
    }
    @keyframes caret {
      50% {
        opacity: 0;
      }
    }
    @media (prefers-reduced-motion: reduce) {
      div.open > :last-child::after,
      div.open:empty::after {
        animation: none;
      }
    }
  `,
  host: { '[class.streaming]': 'streaming()' },
})
export class MarkdownView {
  readonly markdown = input.required<string>();
  readonly streaming = input(false);

  private readonly renderer = inject(MARKDOWN_RENDERER);
  protected readonly blocks = computed(() =>
    this.renderer.blocks(this.markdown(), { streaming: this.streaming() }),
  );
}
