/**
 * The chat's keys as one pure decision (spec 5.2 to 5.4), so every case has a
 * test. The composer reads the event and the chat's situation, asks this, and
 * acts. The keys follow Claude Code where a browser allows it; the shortcut
 * sheet names the fallback where it does not (CHAT-KEY rows).
 */

/** Two presses of Escape this close together are one Esc Esc (spec 5.3). */
export const DOUBLE_ESC_MS = 500;

export interface KeyContext {
  key: string;
  /** The physical key (`KeyR`); letter chords read it so layouts never matter. */
  code?: string;
  shiftKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  /** `getModifierState('AltGraph')`: the key types a character on this layout. */
  altGraph?: boolean;
  /** `isComposing`, or keyCode 229 (an IME is composing). */
  composing: boolean;
  /** The last input came from a touch keyboard (CHAT-PHONE-6). */
  touchKeyboard: boolean;
  /** Focus is in the composer's text box. */
  inComposer: boolean;
  composerEmpty: boolean;
  /** A sheet, menu or dialog is open above the chat (SHEET_STACK). */
  sheetOpen: boolean;
  /** A sent or queued message is open for editing. */
  editing: boolean;
  queueCount: number;
  running: boolean;
  /** Mac keys: Ctrl+letter for chat keys and Cmd+Enter (spec 5.2). */
  mac?: boolean;
  /** A popover hangs on the composer: a list (palette, mentions) or a panel (btw). */
  popover?: 'list' | 'panel' | null;
  /** The list popover has a highlighted row. */
  popoverActive?: boolean;
  /** Focus is on a confirm card (Esc answers No). */
  confirmFocused?: boolean;
  /** Stop was pressed and the turn has not ended. */
  stopping?: boolean;
  /** When the last lone Escape armed Esc Esc, and the time now (ms). */
  escArmedAt?: number | null;
  now?: number;
  /** The caret sits on the first or last line of the text, or at its very end. */
  caretOnFirstLine?: boolean;
  caretOnLastLine?: boolean;
  caretAtEnd?: boolean;
  /** No text is selected in the box, so Ctrl+C has nothing to copy. */
  selectionEmpty?: boolean;
  /** The character just before the caret ("\" + Enter is a newline). */
  charBeforeCaret?: string;
  /** Up has walked into prompt history, so Down walks back. */
  browsingHistory?: boolean;
  /** A ghost suggestion shows in the empty box. */
  ghost?: boolean;
  /** The settings switch for single keys such as "?" (CHAT-KEY-3). */
  singleKeys?: boolean;
  /** The settings switch "Shift+Tab changes mode" (on by default). */
  shiftTabMode?: boolean;
}

export type KeyAction =
  | 'send'
  | 'send_now'
  /** Leave the key to the text box: it types the newline itself. */
  | 'newline'
  /** Insert a newline at the caret (Alt+Enter, Ctrl+J). */
  | 'insert_newline'
  /** Remove the "\" before the caret, then insert a newline. */
  | 'newline_backslash'
  | 'close_popover'
  | 'close_sheet'
  | 'cancel_edit'
  | 'confirm_no'
  | 'stop'
  | 'esc_arm'
  | 'clear_draft'
  | 'open_rewind'
  | 'return_queue'
  | 'history_prev'
  | 'history_next'
  | 'history_search'
  | 'stash'
  | 'expand'
  | 'cycle_mode'
  | 'shortcut_sheet'
  | 'accept_ghost'
  | 'list_prev'
  | 'list_next'
  | 'list_first'
  | 'list_last'
  | 'list_page_prev'
  | 'list_page_next'
  | 'list_pick'
  | 'none';

/** The letter of a key from its physical code, so Alt and Option never change it. */
export function keyLetter(c: { code?: string; key: string }): string {
  if (c.code?.startsWith('Key')) return c.code.slice(3).toLowerCase();
  return c.key.length === 1 ? c.key.toLowerCase() : c.key;
}

/** AltGr (or Ctrl+Alt, how Windows reports it) types a character: never a chat key. */
export function isAltGraph(c: {
  ctrlKey: boolean;
  altKey: boolean;
  metaKey?: boolean;
  altGraph?: boolean;
}): boolean {
  return !!c.altGraph || (c.ctrlKey && c.altKey && !c.metaKey);
}

/**
 * A chat letter chord: Alt+letter on Windows and Linux, Ctrl+letter on a Mac,
 * where Option types characters such as ø and ß (spec 5.2).
 */
export function chatChord(c: KeyContext, letter: string, shift = false): boolean {
  if (isAltGraph(c) || c.metaKey || c.shiftKey !== shift) return false;
  if (keyLetter(c) !== letter) return false;
  return c.mac ? c.ctrlKey && !c.altKey : c.altKey && !c.ctrlKey;
}

function plain(c: KeyContext): boolean {
  return !c.shiftKey && !c.ctrlKey && !c.metaKey && !c.altKey;
}

/**
 * The action for one keydown. Escape acts on the first that applies
 * (spec 5.4): a popover, a sheet, an edit, a confirm card, the running turn
 * (queued rows stay), then Esc Esc clears the draft or opens Rewind.
 */
export function composerKeyAction(c: KeyContext): KeyAction {
  if (c.composing) return 'none';
  const list = c.popover === 'list';
  if (c.key === 'Escape') return escapeAction(c);
  if (isAltGraph(c) && c.key !== 'Enter') return 'none';

  switch (c.key) {
    case 'Enter':
      return enterAction(c, list);
    case 'ArrowUp':
      if (list && plain(c)) return 'list_prev';
      if (!c.inComposer || !plain(c) || c.caretOnFirstLine === false) return 'none';
      return c.queueCount > 0 && c.composerEmpty ? 'return_queue' : 'history_prev';
    case 'ArrowDown':
      if (list && plain(c)) return 'list_next';
      if (!c.inComposer || !plain(c) || c.caretOnLastLine === false) return 'none';
      return c.browsingHistory ? 'history_next' : 'none';
    case 'Home':
      return list && plain(c) ? 'list_first' : 'none';
    case 'End':
      return list && plain(c) ? 'list_last' : 'none';
    case 'PageUp':
      return list && plain(c) ? 'list_page_prev' : 'none';
    case 'PageDown':
      return list && plain(c) ? 'list_page_next' : 'none';
    case 'Tab':
      if (!c.inComposer || c.ctrlKey || c.metaKey || c.altKey) return 'none';
      if (c.shiftKey) {
        return c.composerEmpty && !c.popover && c.shiftTabMode !== false ? 'cycle_mode' : 'none';
      }
      if (list && c.popoverActive) return 'list_pick';
      return c.ghost && c.composerEmpty ? 'accept_ghost' : 'none';
    case 'ArrowRight':
      return c.inComposer && plain(c) && c.ghost && c.composerEmpty && c.caretAtEnd !== false
        ? 'accept_ghost'
        : 'none';
    case '?':
      return c.inComposer &&
        c.composerEmpty &&
        c.singleKeys !== false &&
        !c.ctrlKey &&
        !c.metaKey &&
        !c.altKey
        ? 'shortcut_sheet'
        : 'none';
  }
  if (!c.inComposer) return 'none';
  if (c.mac && c.ctrlKey && !c.altKey && !c.metaKey && !c.shiftKey) {
    // Readline history keys, as in a Mac terminal and Claude Code.
    const k = keyLetter(c);
    if (k === 'p')
      return list ? 'list_prev' : c.caretOnFirstLine === false ? 'none' : 'history_prev';
    if (k === 'n') {
      if (list) return 'list_next';
      return c.browsingHistory && c.caretOnLastLine !== false ? 'history_next' : 'none';
    }
  }
  if (c.ctrlKey && !c.altKey && !c.metaKey && !c.shiftKey && keyLetter(c) === 'j') {
    return 'insert_newline';
  }
  // Ctrl+C clears the draft as in Claude Code, but only with nothing selected,
  // so copying a selection works as always. Up brings the cleared draft back.
  if (c.ctrlKey && !c.altKey && !c.metaKey && !c.shiftKey && keyLetter(c) === 'c') {
    return c.selectionEmpty && !c.composerEmpty ? 'clear_draft' : 'none';
  }
  if (chatChord(c, 'r')) return 'history_search';
  if (chatChord(c, 's')) return 'stash';
  if (chatChord(c, 'g')) return 'expand';
  return 'none';
}

function enterAction(c: KeyContext, list: boolean): KeyAction {
  if (!c.inComposer) return 'none';
  if (c.ctrlKey || c.metaKey) {
    if (c.altKey) return 'none';
    return c.running ? 'send_now' : 'send';
  }
  if (c.shiftKey) return 'newline';
  if (c.altKey) return c.mac ? 'none' : 'insert_newline';
  if (list && c.popoverActive) return 'list_pick';
  if (c.charBeforeCaret === '\\') return 'newline_backslash';
  return c.touchKeyboard ? 'newline' : 'send';
}

function escapeAction(c: KeyContext): KeyAction {
  if (c.popover) return 'close_popover';
  if (c.sheetOpen) return 'close_sheet';
  if (c.editing) return 'cancel_edit';
  if (c.confirmFocused) return 'confirm_no';
  if (c.running) return c.stopping ? 'none' : 'stop';
  if (!c.inComposer) return 'none';
  const armed = c.escArmedAt != null && c.now != null && c.now - c.escArmedAt <= DOUBLE_ESC_MS;
  if (!armed) return 'esc_arm';
  return c.composerEmpty ? 'open_rewind' : 'clear_draft';
}

/** True for an IME composition keydown (CHAT-KEY-4). */
export function isComposing(e: KeyboardEvent): boolean {
  return e.isComposing || e.keyCode === 229;
}

/** AltGr held, read safely (old engines lack getModifierState). */
export function altGraphHeld(e: KeyboardEvent): boolean {
  try {
    return e.getModifierState?.('AltGraph') ?? false;
  } catch {
    return false;
  }
}

/** Where the caret sits in a text box, for Up, Down and Right. */
export function caretPlace(
  value: string,
  start: number,
  end: number,
): { first: boolean; last: boolean; atEnd: boolean; before: string } {
  const collapsed = start === end;
  return {
    first: collapsed && !value.slice(0, start).includes('\n'),
    last: collapsed && !value.slice(end).includes('\n'),
    atEnd: collapsed && end === value.length,
    before: start > 0 ? value[start - 1] : '',
  };
}

/**
 * Tracks whether typing comes from a touch keyboard: a coarse pointer with no
 * sign of a hardware keyboard (modifier chords, Tab or arrow keys).
 */
export class KeyboardKind {
  private hardwareSeen = false;
  private lastPointer: 'touch' | 'mouse' | 'pen' | null = null;

  constructor(private readonly coarse: () => boolean = defaultCoarse) {}

  pointer(type: string): void {
    this.lastPointer = type === 'touch' ? 'touch' : type === 'pen' ? 'pen' : 'mouse';
    if (this.lastPointer === 'mouse') this.hardwareSeen = true;
  }

  key(e: { key: string; ctrlKey: boolean; metaKey: boolean; altKey: boolean }): void {
    if (
      e.ctrlKey ||
      e.metaKey ||
      e.altKey ||
      ['Tab', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Escape'].includes(e.key)
    ) {
      this.hardwareSeen = true;
    }
  }

  touch(): boolean {
    if (this.lastPointer === 'touch' && !this.hardwareSeen) return true;
    return this.coarse() && !this.hardwareSeen;
  }
}

function defaultCoarse(): boolean {
  return typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
}

/** The keys of a confirm card (spec 5.8): 1, 2, 3, Up and Down, Enter, Tab, Esc. */
export type ConfirmKeyAction =
  | { kind: 'pick'; option: 1 | 2 | 3 }
  | { kind: 'move'; by: 1 | -1 }
  | { kind: 'choose' }
  | { kind: 'comment' }
  | { kind: 'none' };

/**
 * The confirm card's key map. The transcript lane's card calls this and acts.
 * Option 2 ("don't ask again") is absent on suggested orders, so its key does
 * nothing there.
 */
export function confirmKeys(
  e: Pick<KeyContext, 'key' | 'shiftKey' | 'ctrlKey' | 'metaKey' | 'altKey' | 'composing'>,
  opts: { allowRemember: boolean; inComment?: boolean },
): ConfirmKeyAction {
  if (e.composing || e.ctrlKey || e.metaKey || e.altKey) return { kind: 'none' };
  if (e.key === 'Escape') return { kind: 'pick', option: 3 };
  if (opts.inComment) return { kind: 'none' };
  switch (e.key) {
    case '1':
      return { kind: 'pick', option: 1 };
    case '2':
      return opts.allowRemember ? { kind: 'pick', option: 2 } : { kind: 'none' };
    case '3':
      return { kind: 'pick', option: 3 };
    case 'ArrowUp':
      return { kind: 'move', by: -1 };
    case 'ArrowDown':
      return { kind: 'move', by: 1 };
    case 'Enter':
      return e.shiftKey ? { kind: 'none' } : { kind: 'choose' };
    case 'Tab':
      return e.shiftKey ? { kind: 'none' } : { kind: 'comment' };
    default:
      return { kind: 'none' };
  }
}
