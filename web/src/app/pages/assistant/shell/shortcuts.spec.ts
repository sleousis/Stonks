import { SHORTCUT_SHEET, matchPageShortcut } from './shortcuts';

function key(k: string, mods: Partial<KeyboardEventInit> = {}, target?: Element): KeyboardEvent {
  const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...mods });
  if (target) Object.defineProperty(e, 'target', { value: target });
  return e;
}

const body = document.createElement('div');
const field = document.createElement('textarea');
const ctx = (extra = {}) => ({ singleKeys: true, mac: false, ...extra });

describe('matchPageShortcut', () => {
  it('CHAT-KEY-1: Alt+N always starts a new chat, Ctrl+Shift+O and Cmd+Shift+O too', () => {
    expect(matchPageShortcut(key('n', { altKey: true }, body), ctx())).toBe('new-chat');
    expect(matchPageShortcut(key('n', { altKey: true }, field), ctx())).toBe('new-chat');
    expect(matchPageShortcut(key('O', { ctrlKey: true, shiftKey: true }, body), ctx())).toBe(
      'new-chat',
    );
    expect(
      matchPageShortcut(key('o', { metaKey: true, shiftKey: true }, body), ctx({ mac: true })),
    ).toBe('new-chat');
  });

  it('CHAT-KEY-1: on macOS Alt+N types a character in a text field, so it is left alone there', () => {
    expect(
      matchPageShortcut(key('˜', { altKey: true, code: 'KeyN' }, field), ctx({ mac: true })),
    ).toBe(null);
    expect(
      matchPageShortcut(key('˜', { altKey: true, code: 'KeyN' }, body), ctx({ mac: true })),
    ).toBe('new-chat');
  });

  it('CHAT-KEY-3: "/" outside a text field focuses the composer, but not inside one', () => {
    expect(matchPageShortcut(key('/', {}, body), ctx())).toBe('focus-composer');
    expect(matchPageShortcut(key('/', {}, field), ctx())).toBe(null);
  });

  it('CHAT-KEY-3: the settings switch turns every single-key shortcut off', () => {
    expect(matchPageShortcut(key('/', {}, body), ctx({ singleKeys: false }))).toBe(null);
    // Chorded keys stay on.
    expect(matchPageShortcut(key('n', { altKey: true }, body), ctx({ singleKeys: false }))).toBe(
      'new-chat',
    );
  });

  it('CHAT-KEY-5: Ctrl or Cmd+K opens message search, even while typing', () => {
    expect(matchPageShortcut(key('k', { ctrlKey: true }, field), ctx())).toBe('search');
    expect(matchPageShortcut(key('k', { metaKey: true }, body), ctx({ mac: true }))).toBe('search');
  });

  it('CHAT-KEY-6: Ctrl or Cmd+/ opens the shortcut sheet', () => {
    expect(matchPageShortcut(key('/', { ctrlKey: true }, field), ctx())).toBe('shortcut-sheet');
  });

  it('CHAT-KEY-7: Ctrl+Shift+C copies the last answer, and Alt+Shift+C is the listed fallback', () => {
    expect(matchPageShortcut(key('C', { ctrlKey: true, shiftKey: true }, body), ctx())).toBe(
      'copy-last',
    );
    expect(
      matchPageShortcut(key('C', { altKey: true, shiftKey: true, code: 'KeyC' }, body), ctx()),
    ).toBe('copy-last');
  });

  it('CHAT-KEY-9: F6 and Shift+F6 cycle the regions', () => {
    expect(matchPageShortcut(key('F6', {}, field), ctx())).toBe('next-region');
    expect(matchPageShortcut(key('F6', { shiftKey: true }, field), ctx())).toBe('prev-region');
  });

  it('never acts during IME composition', () => {
    const e = key('k', { ctrlKey: true, isComposing: true }, field);
    expect(matchPageShortcut(e, ctx())).toBe(null);
  });

  it('CHAT-KEY-6: the sheet lists every binding with its fallback, both new-chat keys included', () => {
    const keys = SHORTCUT_SHEET(false)
      .map((r) => r.keys)
      .join(' | ');
    expect(keys).toContain('Alt+N');
    expect(keys).toContain('Ctrl+Shift+O');
    expect(keys).toContain('Ctrl+Shift+C');
    expect(keys).toContain('Alt+Shift+C');
    expect(keys).toContain('F6');
    expect(
      SHORTCUT_SHEET(true)
        .map((r) => r.keys)
        .join(' '),
    ).toContain('Cmd+K');
  });
});
