import { t } from '../../../core/i18n/translate';

import { isAltGraph, keyLetter } from '../chat/composer-keys';

/**
 * Page keys of the assistant (spec 5.3, scope P). The chat's own keys
 * (Enter, Escape, Up, Alt+Up/Down) belong to the composer and the chat view;
 * these work anywhere on the page. The page listens in the capture phase so
 * its Ctrl+K and "/" win over the console-wide palette while the assistant is
 * open. Off a Mac chat chords are Alt+letter; on a Mac they are Ctrl+letter,
 * because Option types characters (spec 5.2).
 */
export type PageShortcut =
  | 'new-chat'
  | 'focus-composer'
  | 'search'
  | 'shortcut-sheet'
  | 'copy-last'
  | 'next-region'
  | 'prev-region'
  | 'thinking'
  | 'verbose'
  | 'plan'
  | 'model'
  | 'mode';
export interface ShortcutContext {
  /** The single-key switch in settings (CHAT-KEY-3, WCAG 2.1.4). */
  singleKeys: boolean;
  mac: boolean;
}

export function isTextField(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  if (target instanceof HTMLInputElement) {
    return !['button', 'checkbox', 'radio', 'submit', 'reset', 'range', 'color', 'file'].includes(
      target.type,
    );
  }
  return (target as HTMLElement).isContentEditable === true;
}

export function isMac(nav: Navigator | undefined = globalThis.navigator): boolean {
  const platform =
    (nav as Navigator & { userAgentData?: { platform?: string } })?.userAgentData?.platform ??
    nav?.platform ??
    '';
  return /mac|iphone|ipad/i.test(platform);
}

// Alt and Option change `key` on some layouts (Option+N is "˜" on a Mac): read `code`.
const letter = (e: KeyboardEvent): string => keyLetter(e);

/**
 * A chat chord at page scope: Alt+letter off a Mac, Ctrl+letter on a Mac,
 * never with AltGr held (spec 5.2).
 */
function pageChord(e: KeyboardEvent, mac: boolean, k: string, shift: boolean): boolean {
  if (letter(e) !== k || e.shiftKey !== shift || e.metaKey) return false;
  if (isAltGraph({ ctrlKey: e.ctrlKey, altKey: e.altKey, altGraph: altGraph(e) })) return false;
  return mac ? e.ctrlKey && !e.altKey : e.altKey && !e.ctrlKey;
}

function altGraph(e: KeyboardEvent): boolean {
  try {
    return e.getModifierState?.('AltGraph') ?? false;
  } catch {
    return false;
  }
}

/** The page action for a keydown, or null to leave it alone. */
export function matchPageShortcut(e: KeyboardEvent, ctx: ShortcutContext): PageShortcut | null {
  if (e.isComposing || e.keyCode === 229) return null;
  const k = letter(e);
  const mod = ctx.mac ? e.metaKey : e.ctrlKey;
  const inField = isTextField(e.target);

  if (e.key === 'F6') return e.shiftKey ? 'prev-region' : 'next-region';
  if (mod && !e.shiftKey && !e.altKey && k === 'k') return 'search';
  if (mod && !e.shiftKey && !e.altKey && (e.key === '/' || e.code === 'Slash')) {
    return 'shortcut-sheet';
  }
  if (mod && e.shiftKey && !e.altKey && k === 'o') return 'new-chat';
  if (mod && e.shiftKey && !e.altKey && k === 'c') return 'copy-last';
  if (e.altKey && e.shiftKey && !mod && k === 'c') return 'copy-last';
  if (e.altKey && !e.shiftKey && !e.ctrlKey && !e.metaKey && k === 'n') {
    // On macOS Option+N types a character, so inside a field it stays a character.
    if (ctx.mac && inField) return null;
    return 'new-chat';
  }
  // Chat chords (spec 5.3). Mac: Ctrl+Shift+T thinking, Ctrl+O verbose, Ctrl+T plan,
  // Ctrl+Shift+P model, Ctrl+M mode. Elsewhere: Alt+T, Alt+O, Alt+Shift+T, Alt+P, Alt+M.
  if (ctx.mac) {
    if (pageChord(e, true, 't', true)) return 'thinking';
    if (pageChord(e, true, 'o', false)) return 'verbose';
    if (pageChord(e, true, 't', false)) return 'plan';
    if (pageChord(e, true, 'p', true)) return 'model';
    if (pageChord(e, true, 'm', false)) return 'mode';
  } else {
    if (pageChord(e, false, 't', false)) return 'thinking';
    if (pageChord(e, false, 'o', false)) return 'verbose';
    if (pageChord(e, false, 't', true)) return 'plan';
    if (pageChord(e, false, 'p', false)) return 'model';
    if (pageChord(e, false, 'm', false)) return 'mode';
  }
  if (ctx.singleKeys && !inField && !e.ctrlKey && !e.metaKey && !e.altKey && e.key === '/') {
    return 'focus-composer';
  }
  return null;
}

export interface ShortcutRow {
  keys: string;
  action: string;
  /** Set on single keys only, which the settings switch turns off (F15). */
  single?: boolean;
  note?: string;
}

/**
 * Every binding the page and the chat know, with the platform's keys and the
 * fallback (CHAT-KEY-6). Where a browser keeps Claude Code's key, the note
 * says which key is used instead.
 */
export function SHORTCUT_SHEET(mac: boolean): readonly ShortcutRow[] {
  const m = mac ? 'Cmd' : 'Ctrl';
  const c = (k: string, shift = false) =>
    mac ? `Ctrl+${shift ? 'Shift+' : ''}${k}` : `Alt+${shift ? 'Shift+' : ''}${k}`;
  return [
    { keys: 'Enter', action: t('Send, or queue while an answer runs') },
    {
      keys: mac
        ? t('Shift+Enter, Ctrl+J or \\ then Enter')
        : t('Shift+Enter, Alt+Enter, Ctrl+J or \\ then Enter'),
      action: t('New line'),
    },
    { keys: `${m}+Enter`, action: t('Send, or send now into the running answer') },
    {
      keys: 'Esc',
      action: t(
        'Close a list or sheet, cancel an edit, then stop the answer. Queued messages stay.',
      ),
    },
    { keys: t('Esc Esc'), action: t('Clear the message box, or open Rewind when it is empty') },
    {
      keys: 'Ctrl+C',
      action: t('Clear the message box when nothing is selected. Up brings it back.'),
      note: mac ? undefined : t('With text selected, Ctrl+C copies as usual.'),
    },
    {
      keys: mac ? t('Up and Down, Ctrl+P and Ctrl+N') : t('Up and Down'),
      action: t('Take queued messages back, then walk what you asked before'),
    },
    {
      keys: c('R'),
      action: t('Search what you asked'),
      note: mac ? undefined : t('Browsers keep Ctrl+R to reload.'),
    },
    {
      keys: c('S'),
      action: t('Stash the message, or bring it back'),
      note: mac ? t('Replaces the text box Ctrl+S.') : t('Browsers keep Ctrl+S to save.'),
    },
    {
      keys: c('G'),
      action: t('Expand the message box'),
      note: mac ? undefined : t('Browsers keep Ctrl+G to find.'),
    },
    {
      keys: mac ? t('Shift+Tab or Ctrl+M') : t('Shift+Tab or Alt+M'),
      action: t('Change what the assistant may do'),
      note: t('Shift+Tab works in an empty message box.'),
    },
    {
      keys: c('T', mac),
      action: t('Thinking on or off'),
    },
    {
      keys: c('O'),
      action: t('Show all steps'),
      note: mac ? t('Replaces the text box Ctrl+O.') : t('Browsers keep Ctrl+O to open a file.'),
    },
    {
      keys: mac ? 'Ctrl+T' : 'Alt+Shift+T',
      action: t('Show or hide the plan'),
      note: mac ? t('Replaces the text box Ctrl+T.') : t('Browsers keep Ctrl+T for a new tab.'),
    },
    { keys: c('P', mac), action: t('Change the model') },
    { keys: '/', action: t('Commands and skills, at the start or after a space') },
    { keys: '@', action: t('Add an instrument, portfolio, strategy or other item') },
    { keys: '?', action: t('This list, in an empty message box'), single: true },
    {
      keys: t('Tab or Right'),
      action: t('Accept the highlighted row'),
      note: t('In an empty message box it writes the first follow-up question.'),
    },
    {
      keys: '/',
      action: t('Go to the message box, outside a text field'),
      single: true,
    },
    {
      keys: t('Alt+N or {m}+Shift+O', { m }),
      action: t('New chat'),
      note: t('Some browsers keep {m}+Shift+O for bookmarks; Alt+N always works.', { m }),
    },
    { keys: `${m}+K`, action: t('Search your chats') },
    { keys: `${m}+/`, action: t('This list') },
    {
      keys: t('{m}+Shift+C or Alt+Shift+C', { m }),
      action: t('Copy the last answer'),
      note: t('Where the browser keeps {m}+Shift+C, use Alt+Shift+C.', { m }),
    },
    {
      keys: t('F6 and Shift+F6'),
      action: t('Move between the chat list, the chat and the message box'),
    },
    {
      keys: t('Alt+Up and Alt+Down'),
      action: t('Move between messages; Enter opens its actions'),
    },
    {
      keys: t('Up, Down, Home, End, Page Up, Page Down'),
      action: t('Move in an open list. Enter or Tab picks, Esc closes.'),
    },
  ];
}
