/**
 * The copy deck rows the page shell shows (flows.md "Copy Deck", spec
 * section 10). Each string sits under its row ID so a spec asserts the row,
 * never retyped words. Values in braces come in through the small builders.
 * CONSOLE-CORE keeps the chat's own rows in `chat/copy.ts`.
 */
export const COPY = {
  'C-NOTICE-1':
    'AI assistant on a local model. It can be wrong, gives no financial advice and never places orders.',
  'C-NOTICE-2': 'Check figures before you act on them.',
  'C-FIRST-1-TITLE': 'How the assistant works',
  'C-FIRST-1-BODY':
    'AI assistant on a local model. It can be wrong, gives no financial advice and never places orders. It reads your Stonks data with your permissions. It can suggest an order, but only you can approve it in Approvals with a code from your authenticator app. PAPER means pretend money, LIVE means real money. Checked figures show where they came from; unchecked ones are marked Unverified.',
  'C-FIRST-1-BUTTON': 'Got it',
  'C-EMPTY-TITLE': 'Ask about your desk',

  'C-ENV-1': 'Research only',
  'C-ENV-2': 'Can suggest orders',
  'C-ENV-4': 'Research only: your role cannot suggest orders.',
  'C-ENV-5': 'Ask before any change',
  'C-ENV-8': 'What the assistant can do now',
  'C-ENV-8-LINK': 'Stop trading',
  'C-HEAD-1': 'No skill',
  'C-HEAD-4': 'Thinking',

  'C-SEND-6': 'Too many messages.',
  'C-SEND-7': "Today's assistant limit is used up.",

  'C-ATT-1': 'Up to 5 files, 50 MB each. Video up to 60 s.',
  'C-ATT-3': 'Only 5 files per message.',
  'C-ATT-5': 'This file type cannot be read. Use text, CSV, Markdown, PDF, an image or a video.',
  'C-ATT-6': 'The server is low on disk, so uploads are paused. Text still sends.',
  'C-ATT-7': 'This model cannot see images. Only the file name and size are sent.',
  'C-ATT-8': 'Upload failed.',
  'C-ATT-10': 'This browser cannot read this video. Try a shorter MP4.',
  'C-ATT-11': 'This photo format cannot be converted. Choose a JPEG or PNG.',
  'C-ATT-12': 'No longer seen by the model.',
  'C-ATT-12-BUTTON': 'Include again',
  'C-ATT-14': 'This model cannot see video frames. Only the length and size are sent.',
  'C-ATT-15': 'This PDF is a scan that could not be read. Paste its text instead.',
  'C-ATT-16': 'Stonks cannot use the camera. Allow it in your browser settings, or choose Files.',
  'C-ATT-17': 'Uploads when you are back online.',
  'C-ATT-18': 'Reading stopped. Choose the video again.',
  'C-ATT-19': 'Password-protected PDFs cannot be read. Save a copy without the password.',

  'C-LIST-1': ['Today', 'Yesterday', 'Previous 7 days', 'Older'] as const,
  'C-LIST-2-RUNNING': 'Answering',
  'C-LIST-2-ORDER': 'Suggested order waiting',
  'C-LIST-3': 'No chats yet.',
  'C-LIST-3-BUTTON': 'New chat',
  'C-LIST-4-BUTTON': 'Search message text',
  'C-LIST-5': 'Cannot load your chats.',
  'C-LIST-6': 'Chat deleted.',
  'C-LIST-7': 'Deleted chats are kept for 7 days.',
  'C-LIST-8': 'This chat was deleted in another tab.',
  'C-LIST-14': 'Delete forever now',
  'C-LIST-14-ASK': 'The chat, its files and its history are removed now and cannot be restored.',
  'C-DEL-1': 'This chat has a suggested order waiting for you.',
  'C-DEL-1-DISCARD': 'Delete chat and discard order',
  'C-DEL-1-KEEP': 'Delete chat and keep order',
  'C-DEL-2': 'A copy you shared for review is kept.',

  'C-SKILL-1': 'You have no skills yet.',
  'C-SKILL-1-BUTTON': 'New skill',
  'C-SKILL-2': ['Built-in', 'My skills'] as const,
  'C-SKILL-3-ANY': 'Any tool this chat may use',
  'C-SKILL-3-ONLY': 'Only these tools',
  'C-SKILL-4': 'Name: use 1 to 64 lowercase letters, digits or hyphens.',
  'C-SKILL-5': 'Fill in Description. Say what the skill does and when to use it.',
  'C-SKILL-9': 'Skill deleted. This chat now runs without a skill.',
  'C-SKILL-10': 'Your role can no longer use this tool.',
  'C-SKILL-11': 'Built-in skills cannot be edited.',
  'C-SKILL-11-BUTTON': 'Copy to my skills',

  'C-MEM-1': 'This chat is getting long.',
  'C-MEM-1-BUTTON': 'Summarize and continue',

  'C-OFF-1': 'Offline. You can read chats; new messages wait for the connection.',
  'C-STATE-1': 'Assistant not set up. Set the model address in Settings, then reload.',
  'C-STATE-2': 'Assistant not set up. Ask your admin.',
  'C-ERR-9': 'Sign in again. Your message is kept.',

  'C-A11Y-19': 'Copied',
} as const;

export type CopyId = keyof typeof COPY;

/** 18:42 in the person's zone (default Europe/Berlin). */
export function hhmm(epochMs: number, timeZone = 'Europe/Berlin', locale = 'en-GB'): string {
  try {
    return new Intl.DateTimeFormat(locale, {
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
      timeZone,
    }).format(epochMs);
  } catch {
    return new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' }).format(epochMs);
  }
}

/** "1 change" / "3 changes" through Intl.PluralRules (spec section 10). */
export function plural(n: number, one: string, other: string, locale = 'en-GB'): string {
  const form = new Intl.PluralRules(locale).select(n);
  return `${n} ${form === 'one' ? one : other}`;
}

/** File sizes in the chip: "812 KB", "3.4 MB". */
export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export const copy = {
  envPaused: (until: string, reason: string) =>
    reason ? `Paused until ${until}: ${reason}` : `Paused until ${until}`, // C-ENV-3
  envHalt: (scope: string) =>
    `Trading stopped for ${scope}. The assistant can research but cannot suggest orders.`, // C-ENV-6
  offlineHalt: (scope: string) => `Offline, and trading is stopped for ${scope}.`, // C-OFF-2
  envAsk: (labels: readonly string[]) =>
    labels.length
      ? `These run without asking when it is off: ${labels.join(', ')}.`
      : 'Nothing runs without asking.', // C-ENV-5 hint
  modelOffline: (seconds: number) =>
    `The model is offline. Trying again in ${Math.max(0, Math.ceil(seconds))} s.`, // C-SEND-5
  rateLimited: (at: string) => `Too many messages. Try again at ${at}.`, // C-SEND-6
  dailyCap: (at: string) => `Today's assistant limit is used up. It resets at ${at}.`, // C-SEND-7
  remoteModel: (host: string) =>
    `Chat data leaves this machine: the model is at ${host}. An admin must accept this.`, // C-STATE-3
  context: (pct: number) => `Context ${pct}%`, // C-HEAD-5
  contextName: (pct: number) => `Context ${pct}% used`, // CHAT-A11Y-19
  noTitleMatch: (q: string) => `No chat titles match "${q}".`, // C-LIST-4
  tooLarge: (size: string) => `Too large: ${size}. The limit is 50 MB.`, // C-ATT-2
  videoTooLong: (s: number) => `Video is ${Math.round(s)} s. The limit is 60 s.`, // C-ATT-4
  readingVideo: (pct: number) => `Reading video, ${Math.round(pct)}%.`, // C-ATT-9
  visionModel: (name: string) => `Installed vision model: ${name}.`, // C-ATT-7 extension
  skillSize: (n: number) => `${n.toLocaleString('en-GB')} of 20,000 characters`, // C-SKILL-7
  skillDelete: (name: string) => `Delete ${name}? Chats that use it keep working without it.`, // C-SKILL-6
  skillConflict: (v: number) => `This skill changed in another tab (version ${v}).`, // C-SKILL-8
  skillSaved: (name: string, v: number) => `Saved ${name}, version ${v}.`, // C-SKILL-12
  skillDiscard: (name: string) => `Discard changes to ${name}?`, // C-SKILL-13
  skillImport: (reason: string) => `Cannot import: ${reason}.`, // C-SKILL-14
  suggestedBy: (time: string, quote: string) =>
    `Suggested by the assistant from your message at ${time}: "${quote}"`, // C-ORD-18
  conversationDeleted: 'Conversation deleted', // C-ORD-19
} as const;
