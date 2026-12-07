import { Marked, type Token, type Tokens } from 'marked';

import { heal } from './heal';
import type { MarkdownRenderer, MdAlign, MdBlock, MdCell } from './markdown-renderer';
import { escapeHtml, safeHref, isAppPath, sanitize } from './sanitize';

/**
 * marked with raw HTML off: an `html` token renders as its escaped source,
 * and an external link carries its domain after the text (CHAT-SAFE-16).
 */
function makeMarked(): Marked {
  const m = new Marked({ gfm: true, async: false, breaks: false });
  m.use({
    renderer: {
      html(token: Tokens.HTML | Tokens.Tag) {
        return escapeHtml(token.text);
      },
      link(token: Tokens.Link) {
        const text = this.parser.parseInline(token.tokens);
        const href = safeHref(token.href);
        if (href === null) return text;
        const title = token.title ? ` title="${escapeHtml(token.title)}"` : '';
        const a = `<a href="${escapeHtml(href)}"${title}>${text}</a>`;
        if (isAppPath(href) || href.startsWith('mailto:')) return a;
        let host: string;
        try {
          host = new URL(href).host;
        } catch {
          return text;
        }
        return `${a}<span class="md-domain"> (${escapeHtml(host)})</span>`;
      },
      image(token: Tokens.Image) {
        // Images keep only same-origin and blob sources; the sanitizer enforces it.
        return `<img src="${escapeHtml(token.href)}" alt="${escapeHtml(token.text)}">`;
      },
      checkbox({ checked }: Tokens.Checkbox) {
        return checked ? '[x] ' : '[ ] ';
      },
    },
  });
  return m;
}

/** A code fence counts as closed once its closing fence line has arrived. */
export function fenceClosed(raw: string): boolean {
  const lines = raw.replace(/\s+$/, '').split('\n');
  if (lines.length < 2) return false;
  const open = /^ {0,3}(`{3,}|~{3,})/.exec(lines[0]);
  if (!open) return true; // an indented code block closes by layout
  const fence = open[1];
  const last = lines[lines.length - 1].trim();
  return last.startsWith(fence[0].repeat(fence.length)) && /^[`~]+$/.test(last);
}

/**
 * The default MarkdownRenderer (spec D13, D14). Closed blocks are memoized by
 * their raw text, so a streaming answer re-renders only its open last block
 * (CHAT-STREAM-12); remend heals that tail only.
 */
export class MarkedMarkdownRenderer implements MarkdownRenderer {
  private readonly marked = makeMarked();
  private readonly memo = new Map<string, Omit<MdBlock, 'key'>>();
  /** For tests: how many blocks were rendered rather than served from the memo. */
  renders = 0;

  blocks(markdown: string, opts: { streaming: boolean }): readonly MdBlock[] {
    let tokens: Token[];
    try {
      tokens = this.marked.lexer(markdown).filter((t) => t.type !== 'space' && t.type !== 'def');
    } catch {
      return [{ key: '0:html', kind: 'html', html: `<p>${escapeHtml(markdown)}</p>` }];
    }
    const out: MdBlock[] = [];
    tokens.forEach((token, i) => {
      const last = i === tokens.length - 1;
      const open = opts.streaming && last;
      let body: Omit<MdBlock, 'key'>;
      if (open) {
        body = this.renderOpen(token);
      } else {
        const cached = this.memo.get(token.raw);
        if (cached) body = cached;
        else {
          body = this.render(token, true);
          if (this.memo.size > 2000) this.memo.clear();
          this.memo.set(token.raw, body);
        }
      }
      out.push({ key: `${i}:${body.kind}`, ...body });
    });
    return out;
  }

  private renderOpen(token: Token): Omit<MdBlock, 'key'> {
    if (token.type === 'code') {
      return this.render(token, fenceClosed(token.raw));
    }
    const healed = heal(token.raw);
    let retokens: Token[];
    try {
      retokens = this.marked.lexer(healed).filter((t) => t.type !== 'space');
    } catch {
      retokens = [];
    }
    if (retokens.length === 1) return this.render(retokens[0], false);
    const html = retokens.map((t) => this.htmlOf(t)).join('');
    this.renders++;
    return { kind: 'html', html: sanitize(html) };
  }

  private render(token: Token, closed: boolean): Omit<MdBlock, 'key'> {
    this.renders++;
    try {
      if (token.type === 'code') {
        const t = token as Tokens.Code;
        return {
          kind: 'code',
          code: { lang: (t.lang ?? '').split(/\s/)[0], text: t.text, closed },
        };
      }
      if (token.type === 'table') {
        const t = token as Tokens.Table;
        const cell = (c: Tokens.TableCell): MdCell => ({
          html: sanitize(this.marked.parseInline(c.text, { async: false }) as string),
          text: plainText(c.text),
        });
        return {
          kind: 'table',
          table: {
            head: t.header.map(cell),
            rows: t.rows.map((r) => r.map(cell)),
            align: t.align.map((a) => (a ?? null) as MdAlign),
          },
        };
      }
      return { kind: 'html', html: sanitize(this.htmlOf(token)) };
    } catch {
      return { kind: 'html', html: `<p>${escapeHtml(token.raw)}</p>` };
    }
  }

  private htmlOf(token: Token): string {
    return this.marked.parser([token as Tokens.Generic] as Token[]);
  }
}

/** Plain text of an inline markdown cell, for copy, sort and stacked labels. */
export function plainText(md: string): string {
  return md
    .replace(/`([^`]*)`/g, '$1')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/(\*\*|__|\*|_|~~)/g, '')
    .replace(/\\([\\`*_{}[\]()#+\-.!|])/g, '$1')
    .trim();
}
