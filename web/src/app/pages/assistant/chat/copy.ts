/**
 * The chat's words, keyed by copy deck row (flows.md and spec section 10).
 * Tests assert these IDs instead of retyping strings. Counts are whole
 * sentences through `plural()`, never joined fragments.
 */

const rules = new Intl.PluralRules('en-GB');

/** "1 change" or "3 changes": the count and the right noun form. */
export function plural(n: number, one: string, other: string): string {
  return `${n.toLocaleString('en-GB')} ${rules.select(n) === 'one' ? one : other}`;
}

export const COPY = {
  // Notice
  'C-NOTICE-2': 'Check figures before you act on them.',
  'C-NOTICE-3': 'This is not financial advice. You approve every order yourself.',
  'C-NOTICE-4': 'No order was placed. The assistant cannot place orders.',
  'C-HEAD-7': (portfolio: string, stamp: string) => `Portfolio changed to ${portfolio} ${stamp}.`,
  'C-ENV-7': (name: string) =>
    `Acting across users: ${name}'s data. This is recorded in the audit log.`,

  // Composer and sending
  'C-SEND-1': 'Type a message first.',
  'C-SEND-2': 'Waiting for uploads.',
  'C-SEND-3': 'Over 8,000 characters.',
  'C-SEND-4': 'You are offline.',
  'C-SEND-5': (n: number) => `The model is offline. Trying again in ${n} s.`,
  'C-SEND-6': (hhmm: string) => `Too many messages. Try again at ${hhmm}.`,
  'C-SEND-7': (hhmm: string) => `Today's assistant limit is used up. It resets at ${hhmm}.`,
  'C-SEND-8': 'Another chat is answering. Your message will wait.',
  'C-SEND-9': 'Sending when uploads finish.',
  'C-SEND-10': 'Not sent.',
  'C-SEND-11': 'Waiting for connection.',
  'C-SEND-12': (n: number) => `${n.toLocaleString('en-GB')} of 8,000`,
  'C-SEND-13': 'Ask about your portfolios, instruments or lab runs',
  'C-SEND-14-send': 'Send',
  'C-SEND-14-stop': 'Stop the answer',
  'C-SEND-queue': 'Queue',
  'C-WARN-1': (kind: string) => `This looks like ${kind}. The model keeps it in this chat.`,
  'C-ENV-3': (hhmm: string, reason: string) => `Paused until ${hhmm}: ${reason}`,
  'C-ENV-4': 'Research only: your role cannot suggest orders.',
  'C-STATE-not-configured': 'Assistant not set up.',
  'C-STATE-remote': 'Chat data leaves this machine. An admin must accept this.',

  // Status line
  'C-STAT-1': (n: number) => `Waiting for the model, ${plural(n, 'chat', 'chats')} ahead`,
  'C-STAT-2': 'Loading the model',
  'C-STAT-3': 'Thinking',
  'C-STAT-4': (n: number, max: number, label: string) => `Step ${n} of up to ${max}: ${label}`,
  'C-STAT-5': 'Writing',
  'C-STAT-6': 'Still waiting for the first word',
  'C-STAT-7': 'Reconnecting. The answer continues on the server.',
  'C-STAT-8': 'Waiting for your answer. Answer any time to continue.',
  'C-STAT-9': (n: number) => `No new text for ${n} s.`,
  'C-STAT-10': (reason: string) => `Waiting: ${reason}. Starts when it clears.`,
  'C-STAT-11': 'Thinking took too long. Answering without it.',
  'C-STAT-12': 'Not sent: offline for 5 minutes. Your message is back in the box.',
  'C-STAT-sending': 'Sending',
  'C-STAT-start': 'Starting the answer',
  'C-STAT-loading': (estimateSeconds: number | null, slow: boolean) =>
    slow
      ? 'Starting the model. This load is slower than usual, the server is busy'
      : estimateSeconds
        ? `Starting the model, usually about ${Math.round(estimateSeconds)} s`
        : 'Starting the model',
  'C-STAT-warming': 'Starting the model, almost ready',

  // Endings and errors
  'C-END-1': 'Cut off at the length limit.',
  'C-END-2': 'The model ran out of room before answering.',
  'C-END-3': (n: number) => `Stopped after ${plural(n, 'tool step', 'tool steps')}.`,
  'C-END-4': 'Stopped: the same step repeated three times. Here is what was found.',
  'C-END-5': 'Stopped: the model repeated itself.',
  'C-END-6': 'Stopped. Nothing changed.',
  'C-END-6-changes': (n: number, summary: string) =>
    `Stopped. ${plural(n, 'change stands', 'changes stand')}: ${summary}.`,
  'C-ERR-1': 'Cannot reach the model.',
  'C-ERR-1-admin': 'Check that Ollama is running.',
  'C-ERR-2': 'The model did not answer in 3 s.',
  'C-ERR-3': 'The model took over 90 s to load.',
  'C-ERR-4': 'The model stopped sending for 30 s. The text so far is kept.',
  'C-ERR-5': 'This answer took longer than 5 minutes and was stopped.',
  'C-ERR-6': (n: number) => `The GPU is busy with another program. Trying again in ${n} s.`,
  'C-ERR-7': (x: string, y: string) => `Model ${x} is not installed, using ${y}.`,
  'C-ERR-8': 'Interrupted when Stonks restarted.',
  'C-ERR-9': 'Sign in again. Your message is kept.',
  'C-ERR-10': 'Your session ended, so this answer and your queued messages were stopped.',
  'C-ERR-11': 'This model is not installed.',
  'C-ERR-12': 'The model ran out of GPU memory. Try a shorter chat or turn Thinking off.',
  'C-ERR-13': (n: number) => `The model is busy. Trying again in ${n} s.`,
  'C-ERR-14': 'The model rejected the chat history. Retry starts from a clean copy.',
  'C-ERR-15': 'This chat cannot be changed from here: another device answered first.',
  'C-MEM-2': 'Earlier messages are summarized and no longer sent to the model.',
  'C-MEM-2-plain': 'Earlier messages are no longer sent to the model.',
  'C-MEM-3':
    "This message does not fit in the model's memory. Remove attachments or start a new chat.",
  'C-STALE-1': (date: string) => `Figures in this chat are from ${date}.`,

  // Tool cards and grounding
  'C-TOOL-1': 'Reads',
  'C-TOOL-2': 'Changes data',
  'C-TOOL-4': (reason: string) => `Failed: ${reason}`,
  'C-TOOL-5': (n: number) => `Timed out after ${n} s`,
  'C-TOOL-6': (reason: string) => `Not run: ${reason}`,
  'C-TOOL-7': 'Data store busy, try again',
  'C-TOOL-10': (n: number) =>
    `${plural(n, 'change', 'changes')} from the earlier version still stand.`,
  'C-TOOL-11': (thing: string, subject: string) =>
    subject ? `No ${thing} for ${subject}.` : `No ${thing}.`,
  'C-TOOL-12': (n: number) =>
    `Trimmed: the model saw the first ${n.toLocaleString('en-GB')} characters.`,
  'C-TOOL-13': (shown: number, n: number) => `Showing ${shown} of ${n.toLocaleString('en-GB')}`,
  'C-TOOL-14': 'No longer exists',
  'C-TOOL-15': 'Changes in this turn',
  'C-TOOL-16': 'Done.',
  'C-TOOL-17': 'Open in Stonks',
  'C-TOOL-18': 'Show as table',
  'C-TOOL-18-chart': 'Show as chart',
  'C-TOOL-19-adjusted': 'Adjusted prices',
  'C-TOOL-19-unadjusted': 'Unadjusted prices',
  'C-TOOL-20': 'Some tool groups were turned off to keep the request small.',
  'C-TOOL-21': 'From an outside source',
  'C-TOOL-22': 'Not run: you moved on',
  'C-TOOL-summary': (steps: number, seconds: string, changes: number) =>
    changes > 0
      ? `${plural(steps, 'step', 'steps')}, ${seconds} s, ${plural(changes, 'change', 'changes')}`
      : `${plural(steps, 'step', 'steps')}, ${seconds} s`,
  'C-GRND-1': 'Checking figures',
  'C-GRND-2': 'Figures not checked. Each is marked Unverified.',
  'C-GRND-3': (tool: string, key: string, time: string) => `Source: ${tool}, ${key}, as of ${time}`,
  'C-GRND-4': 'Unverified',
  'C-GRND-4-name': 'Unverified figure',
  'C-GRND-5': (what: string, reason: string) => `Not checked: ${what}, ${reason}.`,
  'C-GRND-6': (day: string, n: number) =>
    `Prices as of ${day} close, ${plural(n, 'session', 'sessions')} old.`,
  'C-GRND-7': 'Most figures here are not checked against Stonks data.',
  'C-GRND-8': 'Not done: no tool ran.',
  'C-GRND-9': 'Not from Stonks data.',
  'C-GRND-10': (oldest: string, newest: string) => `Data from ${oldest} to ${newest}`,
  'C-GRND-11': 'Not added up: PAPER and LIVE figures are kept apart.',
  'C-GRND-12': (date: string) => `This test uses data after the model's training cutoff (${date}).`,
  'C-GRND-13': (time: string, age: string) => `Broker data as of ${time}, last sync ${age}.`,
  'C-GRND-14': 'From model memory, not checked',
  'C-GRND-15': (reason: string) => `Data quality issue: ${reason}`,
  'C-GRND-forecast': 'Model forecast',
  'C-GRND-backtest': 'Backtest, not a promise',

  // Confirming a change
  'C-CONF-1': (label: string) => `${label}?`,
  'C-CONF-3': (n: number, m: number | null) =>
    m === null
      ? `Uses about ${plural(n, 'EODHD call', 'EODHD calls')}.`
      : `Uses about ${plural(n, 'EODHD call', 'EODHD calls')}. ${m.toLocaleString('en-GB')} left today.`,
  'C-CONF-4': (n: number, duration: string) =>
    `${plural(n, 'trial', 'trials')}, about ${duration}. Runs on the same machine as the model, so answers will be slower.`,
  'C-CONF-5': 'Waiting for your confirm. Confirm any time to continue.',
  'C-CONF-6': (n: number) =>
    `The earlier answer made ${plural(n, 'change', 'changes')}. They stay.`,

  // Suggested order
  'C-ORD-head': 'Suggested order',
  'C-ORD-1': (stamp: string, side: string, qty: string, ticker: string) =>
    `${stamp} ${side} ${qty} ${ticker}`,
  'C-ORD-2-review': 'Review in Approvals',
  'C-ORD-2-discard': 'Discard',
  'C-ORD-3': (date: string, exchange: string, local: string, extended: boolean) =>
    `Can first execute ${date} ${exchange} (${local}). ${extended ? 'Extended hours allowed' : 'Regular hours only'}.`,
  'C-ORD-4': (hhmm: string) => `Expired at ${hhmm}.`,
  'C-ORD-4-button': 'Re-check price',
  'C-ORD-11': (n: number) =>
    n === 1
      ? 'Withdraw the suggested order and answer again?'
      : `Withdraw ${plural(n, 'suggested order', 'suggested orders')} and answer again?`,
  'C-ORD-11-confirm': 'Withdraw and answer again',
  'C-ORD-11-keep': 'Keep this version',
  'C-ORD-12': (n: number) => `Replaced by version ${n}`,
  'C-ORD-14': (reason: string) => `Voided: ${reason} since this was suggested.`,
  'C-ORD-15': "Waiting for today's trading run to finish.",
  'C-ORD-16':
    'This order is approved and cannot be withdrawn. The new version will not suggest another.',
  'C-ORD-17': (hhmm: string) => `Expires ${hhmm}`,
  'C-ORD-20-halted': 'Trading halted',
  'C-ORD-20-unknown': 'Halt status unknown',
  'C-ORD-21': 'Spreads are often wider near the open and close.',
  'C-ORD-22': (when: string, hhmm: string) => `The submit window opens ${when}. Expires ${hhmm}.`,
  'C-OUT-1': 'No changes. No orders.',
  'C-OUT-2': (n: number, summary: string) =>
    `${plural(n, 'change', 'changes')}: ${summary}. No orders.`,
  'C-OUT-3': (n: number) =>
    `${plural(n, 'suggested order waits', 'suggested orders wait')} in Approvals. Nothing was sent to a broker.`,

  // Queue and edit
  'C-QUEUE-1': 'Queued',
  'C-QUEUE-2': 'Esc moves queued messages back to the message box',
  'C-QUEUE-3': 'Waiting for your other chat.',
  'C-QUEUE-4-card': 'Held: answer the card above first.',
  'C-QUEUE-4-stopped': 'Held after you stopped the answer.',
  'C-QUEUE-4-button': 'Send now',
  'C-QUEUE-5': 'Starts after the edited answer.',
  'C-QUEUE-6': 'Only 10 queued messages per chat.',
  'C-QUEUE-editing': 'Waits while you edit it.',
  'C-QUEUE-return-failed': 'Queued messages could not be moved back. They are still queued.',
  'C-QUEUE-bounced': (reason: string) =>
    `Message not queued: ${reason.replace(/\.$/, '')}. It is back in the message box.`,
  'C-QUEUE-started-while-editing':
    'Your queued message started before the edit was saved. The edited text is in the message box.',
  'C-QUEUE-full': 'Only 10 queued messages per chat. Wait for one to start.',
  'C-STOP-stopping': 'Stopping the answer',
  'C-STOP-stopping-short': 'Stopping',
  'C-STOP-failed': 'Could not stop the answer. Try again.',
  'C-EDIT-not-sent': 'Your edit was not sent. It is open again to try once more.',
  'C-EDIT-1-send': 'Send edit',
  'C-EDIT-1-cancel': 'Cancel',
  'C-EDIT-2': (i: number, n: number) => `Version ${i} of ${n}`,
  'C-EDIT-3': 'Wait for the answer or stop it to edit.',
  'C-EDIT-5': 'Back to editing',

  // Return lines
  'C-BACK-1': (hhmm: string) => `The answer finished at ${hhmm}.`,
  'C-BACK-6': 'A change waits for your confirm.',
  'C-BACK-7': (hhmm: string) => `The assistant asked a question at ${hhmm}.`,
  'C-BACK-8': (n: number) => `${plural(n, 'queued message was', 'queued messages were')} sent.`,
  'C-BACK-answers': (n: number) =>
    `${plural(n, 'answer', 'answers')} finished while you were away.`,
  'C-BACK-orders': (n: number) =>
    `${plural(n, 'suggested order waits', 'suggested orders wait')} in Approvals.`,
  'C-BACK-failed': (n: number) => `${plural(n, 'answer', 'answers')} failed while you were away.`,

  // Feedback
  'C-FB-1': 'What was wrong? (optional)',
  'C-FB-1-share': 'Share this chat for review',

  // Announcements (status region, CHAT-A11Y-5)
  'C-A11Y-1': 'Assistant is answering',
  'C-A11Y-2': (label: string) => `Tool failed: ${label}`,
  'C-A11Y-3': 'Answer ready',
  'C-A11Y-4': 'Suggested order needs review',
  'C-A11Y-5': 'Copied',
  'C-A11Y-6': 'Queued messages moved back to the message box',
  'C-A11Y-7': 'Answer stopped',
  'C-A11Y-8': (reason: string) => `Answer failed: ${reason}`,
  'C-A11Y-9': 'Message queued',
  'C-A11Y-10': 'Waiting for your confirm',
  'C-A11Y-11': 'The assistant asked a question',
  'C-A11Y-12': (i: number, n: number) => `Version ${i} of ${n}`,
  'C-A11Y-13': 'Reconnecting',
  'C-A11Y-14': 'Reconnected',
  'C-A11Y-15': 'Message held until you are online',
  'C-A11Y-16': 'Message returned to the box',
  'C-A11Y-17': 'Editing your message',
  'C-A11Y-18': 'Edit cancelled',
  'C-A11Y-19': 'Copied',
  'C-A11Y-20': 'Queued message removed',
} as const;

export type CopyId = keyof typeof COPY;
