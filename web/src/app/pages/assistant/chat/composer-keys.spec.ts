import { type KeyContext, KeyboardKind, composerKeyAction } from './composer-keys';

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

describe('composerKeyAction', () => {
  it('CHAT-CONV-2: Enter sends and Shift+Enter is a newline on a hardware keyboard', () => {
    expect(composerKeyAction(ctx({}))).toBe('send');
    expect(composerKeyAction(ctx({ shiftKey: true }))).toBe('newline');
  });

  it('CHAT-PHONE-6: on a touch keyboard Enter is a newline', () => {
    expect(composerKeyAction(ctx({ touchKeyboard: true }))).toBe('newline');
  });

  it('CHAT-KEY-2: Ctrl+Enter and Cmd+Enter always send, also on touch', () => {
    expect(composerKeyAction(ctx({ ctrlKey: true }))).toBe('send');
    expect(composerKeyAction(ctx({ metaKey: true, touchKeyboard: true }))).toBe('send');
    expect(composerKeyAction(ctx({ ctrlKey: true, shiftKey: true }))).toBe('send');
  });

  it('CHAT-KEY-4: nothing sends while an IME composition is active', () => {
    expect(composerKeyAction(ctx({ composing: true }))).toBe('none');
    expect(composerKeyAction(ctx({ composing: true, ctrlKey: true }))).toBe('none');
    expect(composerKeyAction(ctx({ key: 'Escape', composing: true, running: true }))).toBe('none');
  });

  it('CHAT-QUEUE-3: with a queue the first Escape returns it and the second stops the turn', () => {
    const first = composerKeyAction(ctx({ key: 'Escape', queueCount: 2, running: true }));
    expect(first).toBe('return_queue');
    const second = composerKeyAction(ctx({ key: 'Escape', queueCount: 0, running: true }));
    expect(second).toBe('stop');
  });

  it('CHAT-QUEUE-16: with no queue Escape stops the turn, from the composer or the transcript', () => {
    expect(composerKeyAction(ctx({ key: 'Escape', running: true }))).toBe('stop');
    expect(composerKeyAction(ctx({ key: 'Escape', running: true, inComposer: false }))).toBe(
      'stop',
    );
    expect(composerKeyAction(ctx({ key: 'Escape', running: false }))).toBe('none');
  });

  it('CHAT-QUEUE-16: an open sheet closes first, then an edit, before the queue or the turn', () => {
    expect(
      composerKeyAction(
        ctx({ key: 'Escape', sheetOpen: true, editing: true, queueCount: 1, running: true }),
      ),
    ).toBe('close_sheet');
    expect(
      composerKeyAction(ctx({ key: 'Escape', editing: true, queueCount: 1, running: true })),
    ).toBe('cancel_edit');
  });

  it('CHAT-QUEUE-5: Up in an empty composer edits the last queued row, else says editing waits, else edits the last message', () => {
    expect(
      composerKeyAction(ctx({ key: 'ArrowUp', composerEmpty: true, queueCount: 1, running: true })),
    ).toBe('edit_last_queued');
    expect(composerKeyAction(ctx({ key: 'ArrowUp', composerEmpty: true, running: true }))).toBe(
      'announce_edit_blocked',
    );
    expect(composerKeyAction(ctx({ key: 'ArrowUp', composerEmpty: true }))).toBe(
      'edit_last_message',
    );
    expect(composerKeyAction(ctx({ key: 'ArrowUp', composerEmpty: false }))).toBe('none');
    expect(composerKeyAction(ctx({ key: 'ArrowUp', composerEmpty: true, altKey: true }))).toBe(
      'none',
    );
  });

  it('CHAT-SKILL: "/" in an empty composer opens the skill menu', () => {
    expect(composerKeyAction(ctx({ key: '/', composerEmpty: true }))).toBe('skill_menu');
    expect(composerKeyAction(ctx({ key: '/', composerEmpty: false }))).toBe('none');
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
