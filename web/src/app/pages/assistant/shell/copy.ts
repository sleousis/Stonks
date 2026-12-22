/**
 * The copy deck rows the page shell shows (flows.md "Copy Deck", spec
 * section 10). Each string sits under its row ID so a spec asserts the row,
 * never retyped words. Values in braces come in through the small builders.
 * CONSOLE-CORE keeps the chat's own rows in `chat/copy.ts`.
 */
import { msg, t } from '../../../core/i18n/translate';
import { personZone, wordsLocale } from '../../../core/format/format';

const EN = {
  'C-NOTICE-1': msg(
    'AI assistant on a local model. It can be wrong, gives no financial advice and never places orders.',
  ),
  'C-NOTICE-2': msg('Check figures before you act on them.'),
  'C-FIRST-1-TITLE': msg('How the assistant works'),
  'C-FIRST-1-BODY': msg(
    'AI assistant on a local model. It can be wrong, gives no financial advice and never places orders. It reads your Stonks data with your permissions. It can suggest an order, but only you can approve it in Approvals with a code from your authenticator app. PAPER means pretend money, LIVE means real money. Checked figures show where they came from; unchecked ones are marked Unverified.',
  ),
  'C-FIRST-1-BUTTON': msg('Got it'),
  'C-EMPTY-TITLE': msg('Ask about your desk'),
  'C-TEMP-TOGGLE': msg('Temporary chat'),
  'C-TEMP-LINE': msg(
    'Temporary chat. It is not saved, not in your chats or search, and is erased 5 minutes after the last answer.',
  ),
  'C-TEMP-MEMORY': msg(
    'A temporary chat saves nothing to memory. Add the note in Assistant settings.',
  ),

  'C-ENV-1': msg('Research only'),
  'C-ENV-2': msg('Can suggest orders'),
  'C-ENV-4': msg('Research only: your role cannot suggest orders.'),
  'C-ENV-5': msg('Ask before any change'),
  'C-ENV-8': msg('What the assistant can do now'),
  'C-ENV-8-LINK': msg('Stop trading'),
  'C-HEAD-1': msg('No skill'),
  'C-HEAD-1-GONE': msg('Skill deleted'),
  'C-HEAD-4': msg('Thinking'),

  'C-SEND-6': msg('Too many messages.'),
  'C-SEND-7': msg("Today's assistant limit is used up."),

  'C-ATT-1': msg('Up to 5 files, 50 MB each. Video up to 60 s.'),
  'C-ATT-3': msg('Only 5 files per message.'),
  'C-ATT-5': msg(
    'This file type cannot be read. Use text, CSV, Markdown, PDF, an image or a video.',
  ),
  'C-ATT-6': msg('The server is low on disk, so uploads are paused. Text still sends.'),
  'C-ATT-7': msg('This model cannot see images. Only the file name and size are sent.'),
  'C-ATT-8': msg('Upload failed.'),
  'C-ATT-10': msg('This browser cannot read this video. Try a shorter MP4.'),
  'C-ATT-11': msg('This photo format cannot be converted. Choose a JPEG or PNG.'),
  'C-ATT-12': msg('No longer seen by the model.'),
  'C-ATT-12-BUTTON': msg('Include again'),
  'C-ATT-14': msg('This model cannot see video frames. Only the length and size are sent.'),
  'C-ATT-15': msg('This PDF is a scan that could not be read. Paste its text instead.'),
  'C-ATT-16': msg(
    'Stonks cannot use the camera. Allow it in your browser settings, or choose Files.',
  ),
  'C-ATT-17': msg('Uploads when you are back online.'),
  'C-ATT-18': msg('Reading stopped. Choose the video again.'),
  'C-ATT-19': msg('Password-protected PDFs cannot be read. Save a copy without the password.'),
  'C-ATT-20': msg(
    'This file is not saved as UTF-8 text. Save it again as UTF-8 (in Excel, CSV UTF-8) and attach it.',
  ),

  'C-LIST-1': [msg('Today'), msg('Yesterday'), msg('Previous 7 days'), msg('Older')] as const,
  'C-LIST-2-RUNNING': msg('Answering'),
  'C-LIST-2-ORDER': msg('Suggested order waiting'),
  'C-LIST-3': msg('No chats yet.'),
  'C-LIST-3-BUTTON': msg('New chat'),
  'C-LIST-4-BUTTON': msg('Search message text'),
  'C-LIST-5': msg('Cannot load your chats.'),
  'C-LIST-6': msg('Chat deleted.'),
  'C-LIST-7': msg('Deleted chats are kept for 7 days.'),
  'C-LIST-8': msg('This chat was deleted in another tab.'),
  'C-LIST-14': msg('Delete forever now'),
  'C-LIST-14-ASK': msg(
    'The chat, its files and its history are removed now and cannot be restored.',
  ),
  'C-DEL-1': msg('This chat has a suggested order waiting for you.'),
  'C-DEL-1-DISCARD': msg('Delete chat and discard order'),
  'C-DEL-1-KEEP': msg('Delete chat and keep order'),
  'C-DEL-2': msg('A copy you shared for review is kept.'),

  'C-SKILL-1': msg('You have no skills yet.'),
  'C-SKILL-1-BUTTON': msg('New skill'),
  'C-SKILL-2': [msg('Built-in'), msg('My skills')] as const,
  'C-SKILL-3-ANY': msg('Any tool this chat may use'),
  'C-SKILL-3-ONLY': msg('Only these tools'),
  'C-SKILL-4': msg('Name: use 1 to 64 lowercase letters, digits or hyphens.'),
  'C-SKILL-5': msg('Fill in Description. Say what the skill does and when to use it.'),
  'C-SKILL-9': msg('Skill deleted. This chat now runs without a skill.'),
  'C-SKILL-10': msg('Your role can no longer use this tool.'),
  'C-SKILL-11': msg('Built-in skills cannot be edited.'),
  'C-SKILL-11-BUTTON': msg('Copy to my skills'),

  'C-MEM-1': msg('This chat is getting long.'),
  'C-MEM-1-BUTTON': msg('Summarize and continue'),
  'C-MEM-4': msg(
    "The model's memory is smaller than the assistant needs, so long chats forget earlier messages.",
  ),
  'C-MEM-4-USER': msg('Ask your admin to give the model more memory.'),
  'C-MEM-5': msg('Saved to memory.'),
  'C-MEM-6': msg('Memory'),
  'C-MEM-7': msg(
    'Notes you asked the assistant to keep. Every chat reads them unless you turn memory off for that chat. Save one with /remember.',
  ),
  'C-MEM-8': msg('Nothing saved yet.'),
  'C-MEM-9': msg('Use my memory in this chat'),

  'C-OFF-1': msg('Offline. You can read chats; new messages wait for the connection.'),
  'C-OFF-READ': msg('Offline. This works again when the connection returns.'),
  'C-STATE-1': msg('Assistant not set up. Set the model address in Settings, then reload.'),
  'C-STATE-2': msg('Assistant not set up. Ask your admin.'),
  'C-ERR-9': msg('Sign in again. Your message is kept.'),

  'C-A11Y-19': msg('Copied'),

  // Keys, palette, history, rewind (spec 8, composer lane).
  'C-KEY-1': msg('? for shortcuts'),
  'C-KEY-2': msg('Draft cleared. Press Up to bring it back.'),
  'C-KEY-3': msg('Stashed'),
  'C-KEY-6': msg('Draft restored'),
  'C-KEY-7': msg('Sent now. It joins the current answer.'),
  'C-KEY-send-now': msg('Send now'),
  'C-KEY-unstash': msg('Bring back'),
  'C-MODE-1': msg('Ask before changes'),
  'C-MODE-2': msg('Changes without asking'),
  'C-MODE-3': msg('Research only'),
  'C-MODE-label': msg('What the assistant may do'),
  'C-CMD-group-commands': msg('Commands'),
  'C-CMD-group-skills': msg('Skills'),
  'C-CMD-label': msg('Commands and skills'),
  'C-MENTION-label': msg('Items to add'),
  'C-MENTION-groups': [
    msg('Instruments'),
    msg('Portfolios'),
    msg('Strategies'),
    msg('Lab runs'),
    msg('Universes'),
    msg('Screens'),
    msg('Watchlists'),
    msg('Factors'),
    msg('Chats'),
  ] as const,
  'C-MENTION-none': msg('Nothing matches.'),
  'C-MENTION-loading': msg('Looking'),
  'C-HIST-1': msg('Search what you asked'),
  'C-HIST-2': [msg('This chat'), msg('All chats')] as const,
  'C-HIST-3': msg('Nothing you asked matches.'),
  'C-REWIND-1': msg('Go back to'),
  'C-REWIND-2': msg('Restore conversation'),
  'C-REWIND-3': msg('Summarize from here'),
  'C-REWIND-4': msg('Summarize up to here'),
  'C-REWIND-6': msg('Never mind'),
  'C-REWIND-7': msg('Add a note for the summary'),
  'C-REWIND-none': msg('Nothing to go back to yet.'),
  'C-BTW-1': msg('Side question, not saved'),
  'C-BTW-2': msg('Waiting for the model to finish the current answer'),
  'C-BTW-ask': msg('Ask'),
  'C-FOOT-more': msg('More'),
  'C-FOOT-verbose': msg('Show all steps'),
  'C-FOOT-history': msg('History'),
  'C-FOOT-model': msg('Model'),
  'C-FOOT-shortcuts': msg('Shortcuts'),
  'C-EXPAND-1': [msg('Expand'), msg('Collapse')] as const,
} as const;

/**
 * The rows in the console language, translated when they are read
 * (REQ-QUAL-I18N-9). A list row comes back as a list of translated texts.
 */
export const COPY: typeof EN = new Proxy(EN, {
  get(target, key, receiver) {
    const value: unknown = Reflect.get(target, key, receiver);
    if (typeof value === 'string') return t(value);
    if (Array.isArray(value)) return value.map((v: string) => t(v));
    return value;
  },
});

export type CopyId = keyof typeof COPY;

/** 18:42 in the person's zone. */
export function hhmm(epochMs: number, timeZone = personZone(), locale = wordsLocale()): string {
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
  mode: (mode: string) => t('Mode: {mode}', { mode }), // C-MODE-4
  cmdNone: (q: string) => t('No commands match "{q}"', { q }), // C-CMD-0
  cmdUnknown: (name: string) => t('Unknown command: {name}. Type / to see commands.', { name }), // C-CMD-unknown
  cmdCount: (n: number) => (n === 1 ? t('1 command') : t('{n} commands', { n })), // spec 5.9
  mentionMore: (group: string) => t('Show more in {group}', { group }), // C-MENTION-more
  mentionCount: (n: number) => (n === 1 ? t('1 item') : t('{n} items', { n })),
  histCount: (n: number) => (n === 1 ? t('1 match') : t('{n} matches', { n })),
  invisible: (n: number) =>
    n === 1 ? t('Removed 1 invisible character.') : t('Removed {n} invisible characters.', { n }), // C-KEY-4
  image: (n: number) => t('Image {n}', { n }), // C-KEY-5
  rewindChanges: (list: string) => t('Changes made after this message stay: {list}', { list }), // C-REWIND-5
  limit: (used: number, max: number) => t('{used} of {max} today', { used, max }), // C-FOOT-limit

  envPaused: (until: string, reason: string) =>
    reason
      ? t('Paused until {until}: {reason}', { until, reason })
      : t('Paused until {until}', { until }), // C-ENV-3
  envHalt: (scope: string) =>
    t('Trading stopped for {scope}. The assistant can research but cannot suggest orders.', {
      scope,
    }), // C-ENV-6
  offlineHalt: (scope: string) => t('Offline, and trading is stopped for {scope}.', { scope }), // C-OFF-2
  envAsk: (labels: readonly string[]) =>
    labels.length
      ? t('These run without asking when it is off: {labels}.', { labels: labels.join(', ') })
      : t('Nothing runs without asking.'), // C-ENV-5 hint
  modelOffline: (seconds: number) =>
    t('The model is offline. Trying again in {n} s.', { n: Math.max(0, Math.ceil(seconds)) }), // C-SEND-5
  rateLimited: (at: string) => t('Too many messages. Try again at {hhmm}.', { hhmm: at }), // C-SEND-6
  dailyCap: (at: string) =>
    t("Today's assistant limit is used up. It resets at {hhmm}.", { hhmm: at }), // C-SEND-7
  remoteModel: (host: string) =>
    t('Chat data leaves this machine: the model is at {host}. An admin must accept this.', {
      host,
    }), // C-STATE-3
  context: (pct: number) => t('Context {pct}%', { pct }), // C-HEAD-5
  contextName: (pct: number) => t('Context {pct}% used', { pct }), // CHAT-A11Y-19
  noTitleMatch: (q: string) => t('No chat titles match "{q}".', { q }), // C-LIST-4
  tooLarge: (size: string) => t('Too large: {size}. The limit is 50 MB.', { size }), // C-ATT-2
  videoTooLong: (s: number) => t('Video is {s} s. The limit is 60 s.', { s: Math.round(s) }), // C-ATT-4
  readingVideo: (pct: number) => t('Reading video, {pct}%.', { pct: Math.round(pct) }), // C-ATT-9
  visionModel: (name: string) => t('Installed vision model: {name}.', { name }), // C-ATT-7 extension
  skillSize: (n: number) => t('{n} of 20,000 characters', { n: n.toLocaleString('en-GB') }), // C-SKILL-7
  skillDelete: (name: string) =>
    t('Delete {name}? Chats that use it keep working without it.', { name }), // C-SKILL-6
  skillConflict: (v: number) => t('This skill changed in another tab (version {v}).', { v }), // C-SKILL-8
  skillSaved: (name: string, v: number) => t('Saved {name}, version {v}.', { name, v }), // C-SKILL-12
  skillDiscard: (name: string) => t('Discard changes to {name}?', { name }), // C-SKILL-13
  skillImport: (reason: string) => t('Cannot import: {reason}.', { reason }), // C-SKILL-14
  skillDryRun: (d: { offered: readonly unknown[]; anyTool: boolean; researchOnly: boolean }) => {
    const n = d.offered.length;
    const head = d.anyTool
      ? n === 1
        ? t('Any tool this chat may use: 1 tool.')
        : t('Any tool this chat may use: {n} tools.', { n })
      : n === 0
        ? t('In this chat it would use no tools.')
        : n === 1
          ? t('In this chat it would use 1 tool:')
          : t('In this chat it would use {n} tools:', { n });
    return d.researchOnly
      ? `${head} ${t('This chat is research only, so tools that change things stay out.')}`
      : head;
  }, // C-SKILL-15
  skillToolOut: (reason: string, category: string | null) => {
    switch (reason) {
      case 'never':
        return t('never used in the chat. Do this in Stonks itself.');
      case 'order_tools_off':
        return t('needs order tools, which an admin keeps off.');
      case 'category_off':
        return t('its group, {category}, is off in this chat.', { category: category ?? '' });
      case 'research_only':
        return t('it changes things, and this chat is research only.');
      case 'unknown':
        return t('not a tool the assistant knows.');
      default:
        return t('not available to your account.');
    }
  }, // C-SKILL-16
  suggestedBy: (time: string, quote: string) =>
    t('Suggested by the assistant from your message at {time}: "{quote}"', { time, quote }), // C-ORD-18
  get conversationDeleted(): string {
    return t('Conversation deleted'); // C-ORD-19
  },
} as const;
