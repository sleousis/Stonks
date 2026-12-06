/**
 * The chat's keys as one pure decision (spec 9.7), so every case has a test.
 * The composer reads the event and the chat's situation, asks this, and acts.
 */

export interface KeyContext {
  key: string;
  shiftKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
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
}

export type KeyAction =
  | 'send'
  | 'newline'
  | 'close_sheet'
  | 'cancel_edit'
  | 'return_queue'
  | 'stop'
  | 'edit_last_queued'
  | 'edit_last_message'
  | 'announce_edit_blocked'
  | 'skill_menu'
  | 'none';

/**
 * - Enter sends on a hardware keyboard, Shift+Enter is a newline (CHAT-CONV-2),
 *   Enter is a newline on a touch keyboard (CHAT-PHONE-6), Ctrl/Cmd+Enter
 *   always sends (CHAT-KEY-2), and nothing sends during IME composition
 *   (CHAT-KEY-4).
 * - Escape acts on the first that applies: an open sheet, an edit, the queue,
 *   the running turn (CHAT-QUEUE-3, CHAT-QUEUE-7, CHAT-QUEUE-16).
 * - Up in an empty composer edits the last queued row, else announces that
 *   editing waits for the turn, else edits your last message (CHAT-QUEUE-5).
 */
export function composerKeyAction(c: KeyContext): KeyAction {
  if (c.composing) return 'none';
  switch (c.key) {
    case 'Enter':
      if (!c.inComposer) return 'none';
      if (c.ctrlKey || c.metaKey) return 'send';
      if (c.shiftKey || c.altKey) return 'newline';
      return c.touchKeyboard ? 'newline' : 'send';
    case 'Escape':
      if (c.sheetOpen) return 'close_sheet';
      if (c.editing) return 'cancel_edit';
      if (c.queueCount > 0) return 'return_queue';
      if (c.running) return 'stop';
      return 'none';
    case 'ArrowUp':
      if (!c.inComposer || !c.composerEmpty || c.shiftKey || c.altKey || c.ctrlKey || c.metaKey)
        return 'none';
      if (c.queueCount > 0) return 'edit_last_queued';
      if (c.running) return 'announce_edit_blocked';
      return 'edit_last_message';
    case '/':
      return c.inComposer && c.composerEmpty && !c.ctrlKey && !c.metaKey ? 'skill_menu' : 'none';
    default:
      return 'none';
  }
}

/** True for an IME composition keydown (CHAT-KEY-4). */
export function isComposing(e: KeyboardEvent): boolean {
  return e.isComposing || e.keyCode === 229;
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
