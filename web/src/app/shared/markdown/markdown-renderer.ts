import { InjectionToken } from '@angular/core';

import { MarkedMarkdownRenderer } from './marked-renderer';

/** One table cell: sanitized inline HTML plus its plain text (for copy and sort). */
export interface MdCell {
  html: string;
  text: string;
}

export type MdAlign = 'left' | 'center' | 'right' | null;

/** One top-level block of an answer. Code and tables render as components, the rest as sanitized HTML. */
export interface MdBlock {
  /** Stable per position, so a streaming block keeps its element (CHAT-STREAM-12). */
  key: string;
  kind: 'html' | 'code' | 'table';
  html?: string;
  code?: { lang: string; text: string; closed: boolean };
  table?: { head: MdCell[]; rows: MdCell[][]; align: MdAlign[] };
}

/**
 * The seam between answers and the markdown libraries (spec D13). Components
 * only see blocks; marked, remend, DOMPurify and highlight.js stay behind it.
 */
export interface MarkdownRenderer {
  blocks(markdown: string, opts: { streaming: boolean }): readonly MdBlock[];
}

export const MARKDOWN_RENDERER = new InjectionToken<MarkdownRenderer>('MARKDOWN_RENDERER', {
  providedIn: 'root',
  factory: () => new MarkedMarkdownRenderer(),
});
