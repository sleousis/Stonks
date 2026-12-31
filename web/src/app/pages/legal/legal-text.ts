import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/** One block of a legal text: a heading, a paragraph or a list. */
export type LegalBlock =
  | { kind: 'heading'; level: 2 | 3; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'list'; items: string[] };

/**
 * The small part of Markdown the legal texts use (`config/legal/*.md`):
 * headings, paragraphs and bullet lists. Read as text and shown through
 * interpolation, never as HTML, so a text can never run script. The
 * document's own `#` title is dropped: the page heading already says it.
 */
export function parseLegal(markdown: string): LegalBlock[] {
  const blocks: LegalBlock[] = [];
  let para: string[] = [];
  let list: string[] | null = null;
  const flush = () => {
    if (para.length) blocks.push({ kind: 'paragraph', text: tidy(para.join(' ')) });
    para = [];
    if (list) blocks.push({ kind: 'list', items: list });
    list = null;
  };
  for (const raw of markdown.replace(/\r\n?/g, '\n').split('\n')) {
    const line = raw.trim();
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    const item = /^[-*]\s+(.*)$/.exec(line);
    if (!line) {
      flush();
    } else if (heading) {
      flush();
      const depth = heading[1].length;
      if (depth > 1)
        blocks.push({ kind: 'heading', level: depth === 2 ? 2 : 3, text: tidy(heading[2]) });
    } else if (item) {
      if (para.length) {
        blocks.push({ kind: 'paragraph', text: tidy(para.join(' ')) });
        para = [];
      }
      (list ??= []).push(tidy(item[1]));
    } else if (list && raw.startsWith('  ')) {
      list[list.length - 1] += ` ${tidy(line)}`;
    } else {
      if (list) {
        blocks.push({ kind: 'list', items: list });
        list = null;
      }
      para.push(line);
    }
  }
  flush();
  return blocks;
}

/** Drop inline emphasis and link marks, keep the words. */
function tidy(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/(\*\*|__)(.+?)\1/g, '$2')
    .replace(/(\*|_)(.+?)\1/g, '$2')
    .replace(/`([^`]+)`/g, '$1');
}

/** A legal text, set for reading: a line of about 75 letters, quiet headings. */
@Component({
  selector: 'app-legal-text',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @for (b of blocks(); track $index) {
      @switch (b.kind) {
        @case ('heading') {
          @if (b.level === 2) {
            <h2>{{ b.text }}</h2>
          } @else {
            <h3>{{ b.text }}</h3>
          }
        }
        @case ('paragraph') {
          <p>{{ b.text }}</p>
        }
        @case ('list') {
          <ul>
            @for (i of b.items; track $index) {
              <li>{{ i }}</li>
            }
          </ul>
        }
      }
    }
  `,
  styles: `
    :host {
      display: block;
      max-width: var(--measure);
      /* The size and ink of the form that asks for it, never fine print (REQ-ACCT-REG-6). */
      color: var(--ink);
      font-size: var(--text-md);
      line-height: var(--leading-body);
    }
    h2,
    h3 {
      margin: var(--space-6) 0 var(--space-2);
      color: var(--ink);
      font-size: var(--text-lg);
      font-weight: var(--weight-title);
      letter-spacing: -0.01em;
    }
    h3 {
      font-size: var(--text-md);
    }
    :host > :first-child {
      margin-top: 0;
    }
    p,
    ul {
      margin: 0 0 var(--space-3);
    }
    ul {
      padding-left: var(--space-5);
    }
    li + li {
      margin-top: var(--space-1);
    }
  `,
})
export class LegalTextView {
  readonly markdown = input.required<string>();
  protected readonly blocks = computed(() => parseLegal(this.markdown()));
}
