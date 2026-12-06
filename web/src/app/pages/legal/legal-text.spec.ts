import { parseLegal } from './legal-text';

describe('parseLegal', () => {
  it('reads headings, paragraphs and lists, dropping the title and inline marks', () => {
    const blocks = parseLegal(
      '# Terms\n\nVersion 1. **Draft** for review.\nSecond line.\n\n## Your account\n- One [link](https://x)\n- Two\n  continued\n\nAfter.',
    );
    expect(blocks).toEqual([
      { kind: 'paragraph', text: 'Version 1. Draft for review. Second line.' },
      { kind: 'heading', level: 2, text: 'Your account' },
      { kind: 'list', items: ['One link', 'Two continued'] },
      { kind: 'paragraph', text: 'After.' },
    ]);
  });

  it('never yields markup: script tags stay text', () => {
    const blocks = parseLegal('<script>alert(1)</script>');
    expect(blocks).toEqual([{ kind: 'paragraph', text: '<script>alert(1)</script>' }]);
  });
});
