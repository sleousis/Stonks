import { t } from '../../../core/i18n/translate';

/**
 * Page keys of the assistant (spec 9.7, SHELL rows). The chat's own keys
 * (Enter, Escape, Up, Alt+Up/Down) belong to the chat view; these work
 * anywhere on the page. The page listens in the capture phase so its Ctrl+K
 * and "/" win over the console-wide palette while the assistant is open.
 */
export type PageShortcut =
  | 'new-chat'
  | 'focus-composer'
  | 'search'
  | 'shortcut-sheet'
  | 'copy-last'
  | 'next-region'
  | 'prev-region';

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

function letter(e: KeyboardEvent): string {
  // Alt and Option change `key` on some layouts (Option+N is "˜" on a Mac): read `code`.
  if (e.code?.startsWith('Key')) return e.code.slice(3).toLowerCase();
  return e.key.length === 1 ? e.key.toLowerCase() : e.key;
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
  if (ctx.singleKeys && !inField && !e.ctrlKey && !e.metaKey && !e.altKey && e.key === '/') {
    return 'focus-composer';
  }
  return null;
}

export interface ShortcutRow {
  keys: string;
  action: string;
  note?: string;
}

/** Every binding the page and the chat know, with fallbacks (CHAT-KEY-6). */
export function SHORTCUT_SHEET(mac: boolean): readonly ShortcutRow[] {
  const m = mac ? 'Cmd' : 'Ctrl';
  return [
    { keys: 'Enter', action: t('Send, or queue while an answer runs') },
    { keys: 'Shift+Enter', action: t('New line') },
    { keys: `${m}+Enter`, action: t('Send') },
    {
      keys: 'Esc',
      action: t('Close a sheet, cancel an edit, move queued messages back, then stop the answer'),
    },
    { keys: 'Up', action: t('Edit your last message, in an empty message box') },
    { keys: '/', action: t('Pick a skill, at the start of an empty message box') },
    {
      keys: '/',
      action: t('Go to the message box, outside a text field'),
      note: t('Single key'),
    },
    { keys: '@', action: t('Add a portfolio, instrument or other item') },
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
  ];
}
