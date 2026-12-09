import {
  DOUBLE_ESC_MS,
  type KeyContext,
  KeyboardKind,
  caretPlace,
  composerKeyAction,
  confirmKeys,
} from './composer-keys';

function ctx(partial: Partial<KeyContext>): KeyContext {
  return {
    key: 'Enter',
    shiftKey: false,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    composing: false,
    touchKeyboard: false,
    inComposer: true,
    composerEmpty: false,
    sheetOpen: false,
    editing: false,
    queueCount: 0,
    running: false,
    ...partial,
  };
}

/** A letter chord as the browser reports it: `code` names the physical key. */
function chord(letter: string, mods: Partial<KeyContext>, mac = false): Partial<KeyContext> {
  return { key: letter, code: `Key${letter.toUpperCase()}`, mac, ...mods };
}

describe('composerKeyAction', () => {
  it('CHAT-CONV-2: Enter sends and Shift+Enter is a newline on a hardware keyboard', () => {
    expect(composerKeyAction(ctx({}))).toBe('send');
    expect(composerKeyAction(ctx({ shiftKey: true }))).toBe('newline');
  });

  it('CHAT-PHONE-6: on a touch keyboard Enter is a newline', () => {
    expect(composerKeyAction(ctx({ touchKeyboard: true }))).toBe('newline');
  });

  it('CHAT-KEY-2: Ctrl+Enter and Cmd+Enter send when idle and send now while a turn runs', () => {
    expect(composerKeyAction(ctx({ ctrlKey: true }))).toBe('send');
    expect(composerKeyAction(ctx({ metaKey: true, mac: true }))).toBe('send');
    expect(composerKeyAction(ctx({ ctrlKey: true, touchKeyboard: true }))).toBe('send');
    expect(composerKeyAction(ctx({ ctrlKey: true, running: true }))).toBe('send_now');
    expect(composerKeyAction(ctx({ metaKey: true, mac: true, running: true }))).toBe('send_now');
  });

  it('spec 5.3: newline keys are Shift+Enter, Alt+Enter off a Mac, Ctrl+J and a backslash before Enter', () => {
    expect(composerKeyAction(ctx({ altKey: true }))).toBe('insert_newline');
    expect(composerKeyAction(ctx({ altKey: true, mac: true }))).toBe('none');
    expect(composerKeyAction(ctx(chord('j', { ctrlKey: true })))).toBe('insert_newline');
    expect(composerKeyAction(ctx(chord('j', { ctrlKey: true }, true)))).toBe('insert_newline');
    expect(composerKeyAction(ctx({ charBeforeCaret: '\\' }))).toBe('newline_backslash');
  });

  it('CHAT-KEY-16: Ctrl+C clears the draft only when nothing is selected, so copy still works', () => {
    expect(composerKeyAction(ctx(chord('c', { ctrlKey: true, selectionEmpty: true })))).toBe(
      'clear_draft',
    );
    expect(composerKeyAction(ctx(chord('c', { ctrlKey: true, selectionEmpty: true }, true)))).toBe(
      'clear_draft',
    );
    // A selection is copied by the browser as usual.
    expect(composerKeyAction(ctx(chord('c', { ctrlKey: true, selectionEmpty: false })))).toBe(
      'none',
    );
    // An empty box has nothing to clear, and Cmd+C on a Mac is always copy.
    expect(
      composerKeyAction(
        ctx(chord('c', { ctrlKey: true, selectionEmpty: true, composerEmpty: true })),
      ),
    ).toBe('none');
    expect(composerKeyAction(ctx(chord('c', { metaKey: true, selectionEmpty: true }, true)))).toBe(
      'none',
    );
    expect(
      composerKeyAction(ctx(chord('c', { ctrlKey: true, shiftKey: true, selectionEmpty: true }))),
    ).toBe('none');
  });

  it('CHAT-KEY-4: nothing acts while an IME composition is active', () => {
    expect(composerKeyAction(ctx({ composing: true }))).toBe('none');
    expect(composerKeyAction(ctx({ key: 'Escape', composing: true, running: true }))).toBe('none');
    expect(composerKeyAction(ctx({ ...chord('r', { altKey: true }), composing: true }))).toBe(
      'none',
    );
  });

  it('spec 5.2: AltGr letters type characters, so no chat key fires on Polish and other layouts', () => {
    // Windows reports AltGr as Ctrl+Alt.
    expect(composerKeyAction(ctx(chord('s', { ctrlKey: true, altKey: true })))).toBe('none');
    expect(composerKeyAction(ctx(chord('r', { altKey: true, altGraph: true })))).toBe('none');
    expect(composerKeyAction(ctx(chord('g', { altKey: true, altGraph: true })))).toBe('none');
  });

  it('spec 5.2: Mac chat keys are Ctrl+letter, never Option+letter, which types ø and ß', () => {
    expect(composerKeyAction(ctx(chord('r', { ctrlKey: true }, true)))).toBe('history_search');
    expect(composerKeyAction(ctx(chord('r', { altKey: true }, true)))).toBe('none');
    expect(composerKeyAction(ctx(chord('s', { altKey: true }, true)))).toBe('none');
    // Cmd+anything is the browser's.
    expect(composerKeyAction(ctx(chord('r', { metaKey: true }, true)))).toBe('none');
  });

  it('spec 5.3: history search, stash and expand are Alt+R, Alt+S, Alt+G off a Mac and Ctrl on a Mac', () => {
    for (const [letter, action] of [
      ['r', 'history_search'],
      ['s', 'stash'],
      ['g', 'expand'],
    ] as const) {
      expect(composerKeyAction(ctx(chord(letter, { altKey: true })))).toBe(action);
      expect(composerKeyAction(ctx(chord(letter, { ctrlKey: true }, true)))).toBe(action);
      // Ctrl+R, Ctrl+S off a Mac stay the browser's.
      expect(composerKeyAction(ctx(chord(letter, { ctrlKey: true })))).toBe('none');
    }
  });

  it('spec 5.3: the letter comes from the physical key, so an Option character still reads as its key', () => {
    expect(composerKeyAction(ctx({ key: 'ß', code: 'KeyS', ctrlKey: true, mac: true }))).toBe(
      'stash',
    );
  });

  describe('Escape order (spec 5.4)', () => {
    it('1: an open popover closes first', () => {
      expect(
        composerKeyAction(
          ctx({ key: 'Escape', popover: 'list', sheetOpen: true, editing: true, running: true }),
        ),
      ).toBe('close_popover');
    });
    it('2: then an open sheet', () => {
      expect(
        composerKeyAction(ctx({ key: 'Escape', sheetOpen: true, editing: true, running: true })),
      ).toBe('close_sheet');
    });
    it('3: then an edit in place', () => {
      expect(composerKeyAction(ctx({ key: 'Escape', editing: true, running: true }))).toBe(
        'cancel_edit',
      );
    });
    it('4: then a focused confirm card answers No', () => {
      expect(composerKeyAction(ctx({ key: 'Escape', confirmFocused: true, running: true }))).toBe(
        'confirm_no',
      );
    });
    it('5: then the running turn stops and queued rows stay; a second Esc while stopping is ignored', () => {
      expect(composerKeyAction(ctx({ key: 'Escape', running: true, queueCount: 2 }))).toBe('stop');
      expect(
        composerKeyAction(ctx({ key: 'Escape', running: true, inComposer: false, queueCount: 2 })),
      ).toBe('stop');
      expect(composerKeyAction(ctx({ key: 'Escape', running: true, stopping: true }))).toBe('none');
    });
    it('6: otherwise the first Esc arms and a second within 500 ms clears the draft or opens Rewind', () => {
      expect(composerKeyAction(ctx({ key: 'Escape' }))).toBe('esc_arm');
      expect(composerKeyAction(ctx({ key: 'Escape', escArmedAt: 1000, now: 1300 }))).toBe(
        'clear_draft',
      );
      expect(
        composerKeyAction(ctx({ key: 'Escape', composerEmpty: true, escArmedAt: 1000, now: 1300 })),
      ).toBe('open_rewind');
      expect(
        composerKeyAction(ctx({ key: 'Escape', escArmedAt: 1000, now: 1000 + DOUBLE_ESC_MS + 1 })),
      ).toBe('esc_arm');
      // Outside the composer a lone Escape does nothing.
      expect(composerKeyAction(ctx({ key: 'Escape', inComposer: false }))).toBe('none');
    });
  });

  it('CHAT-QUEUE: Up on an empty composer takes queued rows back, otherwise walks history', () => {
    expect(
      composerKeyAction(ctx({ key: 'ArrowUp', composerEmpty: true, queueCount: 2, running: true })),
    ).toBe('return_queue');
    expect(composerKeyAction(ctx({ key: 'ArrowUp', composerEmpty: true }))).toBe('history_prev');
    expect(composerKeyAction(ctx({ key: 'ArrowUp', caretOnFirstLine: true }))).toBe('history_prev');
    // In the middle of a multi-line draft Up moves the caret.
    expect(composerKeyAction(ctx({ key: 'ArrowUp', caretOnFirstLine: false }))).toBe('none');
    expect(composerKeyAction(ctx({ key: 'ArrowUp', altKey: true }))).toBe('none');
  });

  it('spec 5.3: Down walks back only while browsing history and at the last line', () => {
    expect(composerKeyAction(ctx({ key: 'ArrowDown', browsingHistory: true }))).toBe(
      'history_next',
    );
    expect(composerKeyAction(ctx({ key: 'ArrowDown' }))).toBe('none');
    expect(
      composerKeyAction(ctx({ key: 'ArrowDown', browsingHistory: true, caretOnLastLine: false })),
    ).toBe('none');
  });

  it('spec 5.3: Ctrl+P and Ctrl+N walk history on a Mac, and stay the browser keys elsewhere', () => {
    expect(composerKeyAction(ctx(chord('p', { ctrlKey: true }, true)))).toBe('history_prev');
    expect(
      composerKeyAction(ctx({ ...chord('n', { ctrlKey: true }, true), browsingHistory: true })),
    ).toBe('history_next');
    expect(composerKeyAction(ctx(chord('p', { ctrlKey: true })))).toBe('none');
    expect(composerKeyAction(ctx(chord('n', { ctrlKey: true })))).toBe('none');
  });

  it('spec 5.3: Shift+Tab cycles the mode only in an empty composer, and the setting turns it off', () => {
    expect(composerKeyAction(ctx({ key: 'Tab', shiftKey: true, composerEmpty: true }))).toBe(
      'cycle_mode',
    );
    expect(composerKeyAction(ctx({ key: 'Tab', shiftKey: true }))).toBe('none');
    expect(
      composerKeyAction(
        ctx({ key: 'Tab', shiftKey: true, composerEmpty: true, shiftTabMode: false }),
      ),
    ).toBe('none');
  });

  it('spec 5.3: "?" in an empty composer opens the shortcut sheet, unless single keys are off', () => {
    expect(composerKeyAction(ctx({ key: '?', shiftKey: true, composerEmpty: true }))).toBe(
      'shortcut_sheet',
    );
    expect(composerKeyAction(ctx({ key: '?', shiftKey: true }))).toBe('none');
    expect(
      composerKeyAction(ctx({ key: '?', shiftKey: true, composerEmpty: true, singleKeys: false })),
    ).toBe('none');
  });

  it('spec 5.3: in a list popover the arrows, Home, End and pages move, Enter and Tab pick', () => {
    const l = { popover: 'list' as const, popoverActive: true };
    expect(composerKeyAction(ctx({ key: 'ArrowUp', ...l }))).toBe('list_prev');
    expect(composerKeyAction(ctx({ key: 'ArrowDown', ...l }))).toBe('list_next');
    expect(composerKeyAction(ctx({ key: 'Home', ...l }))).toBe('list_first');
    expect(composerKeyAction(ctx({ key: 'End', ...l }))).toBe('list_last');
    expect(composerKeyAction(ctx({ key: 'PageUp', ...l }))).toBe('list_page_prev');
    expect(composerKeyAction(ctx({ key: 'PageDown', ...l }))).toBe('list_page_next');
    expect(composerKeyAction(ctx({ key: 'Enter', ...l }))).toBe('list_pick');
    expect(composerKeyAction(ctx({ key: 'Tab', ...l }))).toBe('list_pick');
    expect(composerKeyAction(ctx({ key: 'Escape', ...l }))).toBe('close_popover');
    // No highlight (a typo): Enter sends the text as typed.
    expect(composerKeyAction(ctx({ key: 'Enter', popover: 'list', popoverActive: false }))).toBe(
      'send',
    );
  });

  it('CHAT-KEY-8: Tab or Right at the end accepts the ghost suggestion in an empty box', () => {
    expect(composerKeyAction(ctx({ key: 'Tab', ghost: true, composerEmpty: true }))).toBe(
      'accept_ghost',
    );
    expect(composerKeyAction(ctx({ key: 'ArrowRight', ghost: true, composerEmpty: true }))).toBe(
      'accept_ghost',
    );
    expect(composerKeyAction(ctx({ key: 'Tab', composerEmpty: true }))).toBe('none');
  });

  it('CHAT-PHONE-6: a touch pointer means a touch keyboard until a hardware key shows up', () => {
    const k = new KeyboardKind(() => false);
    k.pointer('touch');
    expect(k.touch()).toBe(true);
    k.key({ key: 'Tab', ctrlKey: false, metaKey: false, altKey: false });
    expect(k.touch()).toBe(false);
    const coarse = new KeyboardKind(() => true);
    expect(coarse.touch()).toBe(true);
  });
});

describe('caretPlace', () => {
  it('knows the first and last line, the end and the character before the caret', () => {
    expect(caretPlace('ab\ncd', 1, 1)).toEqual({
      first: true,
      last: false,
      atEnd: false,
      before: 'a',
    });
    expect(caretPlace('ab\ncd', 5, 5)).toEqual({
      first: false,
      last: true,
      atEnd: true,
      before: 'd',
    });
    // A selection is neither: the arrows move it.
    expect(caretPlace('abc', 0, 2).first).toBe(false);
  });
});

describe('confirmKeys (spec 5.8)', () => {
  const k = (key: string, extra: Partial<KeyContext> = {}) => ({
    key,
    shiftKey: false,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    composing: false,
    ...extra,
  });
  it('1, 2 and 3 pick, Esc is 3, Enter chooses, Tab opens the note', () => {
    expect(confirmKeys(k('1'), { allowRemember: true })).toEqual({ kind: 'pick', option: 1 });
    expect(confirmKeys(k('2'), { allowRemember: true })).toEqual({ kind: 'pick', option: 2 });
    expect(confirmKeys(k('3'), { allowRemember: true })).toEqual({ kind: 'pick', option: 3 });
    expect(confirmKeys(k('Escape'), { allowRemember: true })).toEqual({ kind: 'pick', option: 3 });
    expect(confirmKeys(k('Enter'), { allowRemember: true })).toEqual({ kind: 'choose' });
    expect(confirmKeys(k('ArrowDown'), { allowRemember: true })).toEqual({ kind: 'move', by: 1 });
    expect(confirmKeys(k('Tab'), { allowRemember: true })).toEqual({ kind: 'comment' });
  });
  it('CHAT-SAFE: "don\'t ask again" has no key on a suggested order', () => {
    expect(confirmKeys(k('2'), { allowRemember: false })).toEqual({ kind: 'none' });
  });
  it('typing in the note leaves digits alone, and Esc still answers No', () => {
    expect(confirmKeys(k('1'), { allowRemember: true, inComment: true })).toEqual({ kind: 'none' });
    expect(confirmKeys(k('Escape'), { allowRemember: true, inComment: true })).toEqual({
      kind: 'pick',
      option: 3,
    });
  });
});
