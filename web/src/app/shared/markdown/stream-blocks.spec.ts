import { MarkedMarkdownRenderer } from './marked-renderer';

describe('streaming blocks', () => {
  it('CHAT-STREAM-12: closed blocks are memoized, only the open last block re-renders', () => {
    const r = new MarkedMarkdownRenderer();
    const first = r.blocks('# Title\n\nSome text\n\nMore', { streaming: true });
    const before = r.renders;
    const second = r.blocks('# Title\n\nSome text\n\nMore words', { streaming: true });
    expect(r.renders - before).toBe(1);
    expect(second[0]).toEqual(first[0]);
    expect(second[1].html).toBe(first[1].html);
    expect(second.map((b) => b.key)).toEqual(first.map((b) => b.key));
  });

  it('CHAT-STREAM-12: heals unclosed emphasis in the open tail', () => {
    const r = new MarkedMarkdownRenderer();
    const [b] = r.blocks('This is **very imp', { streaming: true });
    expect(b.html).toContain('<strong>very imp</strong>');
  });

  it('CHAT-STREAM-12: heals an unclosed link to its text only', () => {
    const r = new MarkedMarkdownRenderer();
    const [b] = r.blocks('Read [the guide](https://exa', { streaming: true });
    expect(b.html).toContain('the guide');
    expect(b.html).not.toContain('href="https://exa"');
  });

  it('CHAT-STREAM-12, CHAT-MSG-4: an open code fence stays open until its closing fence', () => {
    const r = new MarkedMarkdownRenderer();
    const [open] = r.blocks('```ts\nconst a = 1', { streaming: true });
    expect(open.kind).toBe('code');
    expect(open.code?.closed).toBe(false);
    const [done] = r.blocks('```ts\nconst a = 1\n```', { streaming: true });
    expect(done.code?.closed).toBe(true);
  });

  it('CHAT-STREAM-12: a finished answer renders every block closed', () => {
    const r = new MarkedMarkdownRenderer();
    const blocks = r.blocks('```ts\nconst a = 1\n```\n\ntext', { streaming: false });
    expect(blocks[0].code?.closed).toBe(true);
  });
});
