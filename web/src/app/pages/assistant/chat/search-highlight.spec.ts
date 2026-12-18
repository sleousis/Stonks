import { HIGHLIGHT_NAME, findMatch, highlightMatch } from './search-highlight';

function message(html: string): HTMLElement {
  const el = document.createElement('div');
  el.innerHTML = html;
  document.body.append(el);
  return el;
}

describe('search highlight (CHAT-LIST-6)', () => {
  afterEach(() => {
    document.body.innerHTML = '';
    delete (window as unknown as { Highlight?: unknown }).Highlight;
  });

  it('finds the whole query first, ignoring case', () => {
    const el = message('<p>Apple fell. Then <b>apple shares</b> rose.</p>');
    const r = findMatch(el, 'APPLE SHARES');
    expect(r?.toString()).toBe('apple shares');
  });

  it('falls back to the first word when the words are apart', () => {
    const el = message('<p>Apple looks steady and shares are flat.</p>');
    expect(findMatch(el, 'apple shares')?.toString()).toBe('Apple');
  });

  it('skips hidden headings and finds nothing for an empty query', () => {
    const el = message('<h3 class="visually-hidden">You said apple</h3><p>An apple a day.</p>');
    const r = findMatch(el, 'apple');
    expect(r?.startContainer.parentElement?.tagName).toBe('P');
    expect(findMatch(el, '   ')).toBeNull();
  });

  it('never throws when lower case changes the length of the text', () => {
    // 'İ' lowers to two characters, so folded offsets run past the node.
    const el = message('<p>İİİ ab</p>');
    expect(() => findMatch(el, 'ab')).not.toThrow();
    expect(() => highlightMatch(el, 'ab')).not.toThrow();
  });

  it('wraps the match in a mark when the browser has no highlight API', () => {
    const el = message('<p>How is apple doing?</p>');
    expect(highlightMatch(el, 'apple')).toBe(true);
    expect(el.querySelector('mark.search-hit')?.textContent).toBe('apple');
    expect(el.hasAttribute('data-search-hit')).toBe(true);
    expect(el.textContent).toBe('How is apple doing?');
  });

  it('paints a CSS highlight when the browser has one, leaving the nodes alone', () => {
    const set: [string, unknown][] = [];
    (window as unknown as { Highlight: unknown }).Highlight = class {
      constructor(readonly range: Range) {}
    };
    const css = window.CSS as unknown as { highlights?: unknown };
    const before = css.highlights;
    css.highlights = { set: (n: string, v: unknown) => set.push([n, v]), delete: () => true };
    try {
      const el = message('<p>How is apple doing?</p>');
      expect(highlightMatch(el, 'apple')).toBe(true);
      expect(el.querySelector('mark')).toBeNull();
      expect(set[0][0]).toBe(HIGHLIGHT_NAME);
    } finally {
      css.highlights = before;
    }
  });

  it('marks nothing when the text has no match', () => {
    const el = message('<p>Nothing here.</p>');
    expect(highlightMatch(el, 'apple')).toBe(false);
    expect(el.hasAttribute('data-search-hit')).toBe(false);
  });
});
