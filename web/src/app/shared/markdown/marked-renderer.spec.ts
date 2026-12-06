import { MarkedMarkdownRenderer, fenceClosed, plainText } from './marked-renderer';

function html(md: string): string {
  return new MarkedMarkdownRenderer()
    .blocks(md, { streaming: false })
    .map((b) => b.html ?? '')
    .join('');
}

describe('MarkedMarkdownRenderer', () => {
  it('CHAT-MSG-1: renders headings, lists, links, inline code and emphasis', () => {
    const out = html('## Plan\n\n- one\n- **two**\n\n1. first\n\nSee `ruff` and [docs](/docs).');
    expect(out).toContain('<h2>Plan</h2>');
    expect(out).toContain('<ul>');
    expect(out).toContain('<strong>two</strong>');
    expect(out).toContain('<ol>');
    expect(out).toContain('<code>ruff</code>');
    expect(out).toContain('<a href="/docs">docs</a>');
  });

  it('CHAT-MSG-1: a fenced code block becomes a code block with its language', () => {
    const blocks = new MarkedMarkdownRenderer().blocks('```python\nprint(1)\n```', {
      streaming: false,
    });
    expect(blocks).toEqual([
      { key: '0:code', kind: 'code', code: { lang: 'python', text: 'print(1)', closed: true } },
    ]);
  });

  it('CHAT-MSG-1, CHAT-A11Y-22: a GFM table becomes a table block with cells and alignment', () => {
    const [block] = new MarkedMarkdownRenderer().blocks(
      '| Ticker | Weight |\n|:--|--:|\n| **AAPL.US** | 1,234.5 |',
      { streaming: false },
    );
    expect(block.kind).toBe('table');
    expect(block.table?.head.map((c) => c.text)).toEqual(['Ticker', 'Weight']);
    expect(block.table?.rows[0][0].html).toContain('<strong>AAPL.US</strong>');
    expect(block.table?.rows[0][0].text).toBe('AAPL.US');
    expect(block.table?.align).toEqual(['left', 'right']);
  });

  it('CHAT-SAFE-13: raw HTML is shown as text, never parsed', () => {
    const out = html('<b>bold</b> and <script>alert(1)</script>');
    expect(out).not.toContain('<b>');
    expect(out).not.toContain('<script');
    expect(out).toContain('&lt;b&gt;');
  });

  it('CHAT-SAFE-16: an external link shows its domain after the text', () => {
    const out = html('[the filing](https://www.sec.gov/x?y=1)');
    expect(out).toContain('target="_blank"');
    expect(out).toContain('rel="noopener noreferrer"');
    expect(out).toContain('(www.sec.gov)');
  });

  it('knows when a fence has closed', () => {
    expect(fenceClosed('```py\nx = 1')).toBe(false);
    expect(fenceClosed('```py\nx = 1\n```')).toBe(true);
    expect(fenceClosed('~~~\nx\n~~~\n')).toBe(true);
  });

  it('reads the plain text of a markdown cell', () => {
    expect(plainText('**AAPL** `x` [a](b)')).toBe('AAPL x a');
  });

  it('never throws on odd input', () => {
    expect(() => html('\u0000[[[``` *** ~~~ |||')).not.toThrow();
  });
});
