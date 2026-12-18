import { MarkedMarkdownRenderer } from './marked-renderer';

/** A long answer of mixed blocks, about `size` characters. */
function longAnswer(size: number): string {
  const parts: string[] = [];
  let n = 0;
  for (let i = 0; parts.join('').length < size; i++) {
    n++;
    switch (i % 5) {
      case 0:
        parts.push(`## Section ${n}\n\n`);
        break;
      case 1:
        parts.push(
          `The portfolio **gained ${n}.4%** this week, led by [AAPL](/tickers/AAPL.US) and ` +
            `steady cash. Fees were *small* and the \`momentum\` strategy kept its weights. `.repeat(
              2,
            ) +
            '\n\n',
        );
        break;
      case 2:
        parts.push(`- first point ${n}\n- second point with \`code\`\n- third point\n\n`);
        break;
      case 3:
        parts.push(
          '```python\n' + `weights = rebalance(book, step=${n})\nprint(weights)\n` + '```\n\n',
        );
        break;
      default:
        parts.push(`| Ticker | Weight |\n|---|---:|\n| AAPL.US | ${n}% |\n| MSFT.US | 12% |\n\n`);
    }
  }
  return parts.join('');
}

describe('streaming a long answer (CHAT-PERF-12)', () => {
  const answer = longAnswer(50_000);
  const chunk = 64;

  function stream(r: MarkedMarkdownRenderer): { lexed: number[]; renders: number[] } {
    const lexed: number[] = [];
    const renders: number[] = [];
    for (let end = chunk; end < answer.length + chunk; end += chunk) {
      const l0 = r.lexed;
      const r0 = r.renders;
      r.blocks(answer.slice(0, end), { streaming: true });
      lexed.push(r.lexed - l0);
      renders.push(r.renders - r0);
    }
    return { lexed, renders };
  }

  it('CHAT-PERF-12: a 50 KB answer streamed chunk by chunk keeps the work per chunk bounded', () => {
    expect(answer.length).toBeGreaterThanOrEqual(50_000);
    const { lexed, renders } = stream(new MarkedMarkdownRenderer());
    const tenth = Math.floor(lexed.length / 10);
    const mean = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length;
    const early = mean(lexed.slice(tenth, 2 * tenth));
    const late = mean(lexed.slice(-tenth));
    // the characters lexed per chunk do not grow with the answer
    expect(late).toBeLessThan(early * 2 + chunk);
    expect(Math.max(...lexed.slice(1))).toBeLessThan(2_000);
    // and only the last blocks render again
    expect(Math.max(...renders)).toBeLessThanOrEqual(3);
  });

  it('CHAT-PERF-12: the streamed blocks match a whole render of the same text', () => {
    const streamed = new MarkedMarkdownRenderer();
    stream(streamed);
    const last = streamed.blocks(answer, { streaming: true });
    const whole = new MarkedMarkdownRenderer().blocks(answer, { streaming: true });
    expect(last).toEqual(whole);
  });

  it('CHAT-PERF-12: an edited or different text is lexed whole again', () => {
    const r = new MarkedMarkdownRenderer();
    r.blocks('# One\n\nfirst words', { streaming: true });
    const before = r.lexed;
    const blocks = r.blocks('# Two\n\nother words', { streaming: true });
    expect(r.lexed - before).toBe('# Two\n\nother words'.length);
    expect(blocks[0].html).toContain('Two');
  });

  it('CHAT-PERF-12: a carriage return falls back to a whole lex and stays correct', () => {
    const r = new MarkedMarkdownRenderer();
    r.blocks('Line one\r\n\r\nLine', { streaming: true });
    const blocks = r.blocks('Line one\r\n\r\nLine two', { streaming: true });
    expect(blocks.map((b) => b.html)).toEqual(
      new MarkedMarkdownRenderer()
        .blocks('Line one\r\n\r\nLine two', { streaming: true })
        .map((b) => b.html),
    );
  });
});
