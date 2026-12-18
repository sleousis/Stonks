import { QUOTE_MAX, answerSelection, quoteBlock, withQuote } from './ask-about';

describe('Ask about this (CHAT-CONV-18)', () => {
  it('quotes the selection as a block, one "> " per line', () => {
    expect(quoteBlock('  Sharpe 1.2\n\n  drawdown 8% ')).toBe('> Sharpe 1.2\n> drawdown 8%');
  });

  it('cuts a long selection and says so', () => {
    const q = quoteBlock('x'.repeat(QUOTE_MAX + 50));
    expect(q.length).toBeLessThanOrEqual(QUOTE_MAX + 3);
    expect(q.endsWith('…')).toBe(true);
  });

  it('puts the quote above what you typed, with room to write under it', () => {
    expect(withQuote('> a', '')).toBe('> a\n\n');
    expect(withQuote('> a', 'why?')).toBe('> a\n\nwhy?');
  });

  describe('answerSelection', () => {
    let root: HTMLElement;
    beforeEach(() => {
      root = document.createElement('div');
      root.innerHTML = `
        <article data-role="user"><p id="u">my question</p></article>
        <article data-role="assistant"><p id="a1">The Sharpe ratio is 1.2.</p><p id="a2">Drawdown 8%.</p></article>
        <article data-role="assistant"><p id="b">Other answer.</p></article>`;
      document.body.appendChild(root);
    });
    afterEach(() => {
      root.remove();
      window.getSelection()?.removeAllRanges();
    });

    function select(fromId: string, toId: string): Selection {
      const sel = window.getSelection()!;
      sel.removeAllRanges();
      const r = document.createRange();
      r.setStart(root.querySelector(`#${fromId}`)!.firstChild!, 0);
      const end = root.querySelector(`#${toId}`)!.firstChild!;
      r.setEnd(end, end.textContent!.length);
      sel.addRange(r);
      return sel;
    }

    it('offers text selected inside one answer', () => {
      expect(answerSelection(select('a1', 'a1'), root)).toBe('The Sharpe ratio is 1.2.');
    });

    it('ignores your own messages, two answers at once and an empty selection', () => {
      expect(answerSelection(select('u', 'u'), root)).toBeNull();
      expect(answerSelection(select('a1', 'b'), root)).toBeNull();
      window.getSelection()!.removeAllRanges();
      expect(answerSelection(window.getSelection(), root)).toBeNull();
      expect(answerSelection(null, root)).toBeNull();
    });
  });
});
