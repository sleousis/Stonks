/**
 * The chat's words, keyed by copy deck row (flows.md and spec section 10).
 * Tests assert these IDs instead of retyping strings. Counts are whole
 * sentences through `plural()`, never joined fragments.
 */

import { msg, t } from '../../../core/i18n/translate';
import { activeFormat } from '../../../core/format/format';

const rules = new Intl.PluralRules('en-GB');

/**
 * "1 change" or "3 changes" in the console language: `one` and `other` are
 * catalogue texts with an {n} for the count (REQ-QUAL-I18N-9).
 */
export function plural(n: number, one: string, other: string): string {
  return t(rules.select(n) === 'one' ? one : other, { n: n.toLocaleString(activeFormat().locale) });
}

const EN = {
  // Notice
  'C-NOTICE-2': msg('Check figures before you act on them.'),
  'C-NOTICE-3': msg('This is not financial advice. You approve every order yourself.'),
  'C-NOTICE-4': msg('No order was placed. The assistant cannot place orders.'),
  'C-HEAD-7': (portfolio: string, stamp: string) =>
    t('Portfolio changed to {portfolio} {stamp}.', { portfolio, stamp }),
  'C-ENV-7': (name: string) =>
    t("Acting across users: {name}'s data. This is recorded in the audit log.", { name }),

  // Composer and sending
  'C-SEND-1': msg('Type a message first.'),
  'C-SEND-2': msg('Waiting for uploads.'),
  'C-SEND-3': msg('Over 8,000 characters.'),
  'C-SEND-4': msg('You are offline.'),
  'C-SEND-5': (n: number) => t('The model is offline. Trying again in {n} s.', { n }),
  'C-SEND-6': (hhmm: string) => t('Too many messages. Try again at {hhmm}.', { hhmm }),
  'C-SEND-7': (hhmm: string) =>
    t("Today's assistant limit is used up. It resets at {hhmm}.", { hhmm }),
  'C-SEND-8': msg('Another chat is answering. Your message will wait.'),
  'C-SEND-9': msg('Sending when uploads finish.'),
  'C-SEND-10': msg('Not sent.'),
  'C-SEND-11': msg('Waiting for connection.'),
  'C-SEND-12': (n: number) => t('{n} of 8,000', { n: n.toLocaleString('en-GB') }),
  'C-SEND-13': msg('Ask about your portfolios, instruments or lab runs'),
  'C-SEND-14-send': msg('Send'),
  'C-SEND-14-stop': msg('Stop the answer'),
  'C-SEND-queue': msg('Queue'),
  'C-WARN-1': (kind: string) =>
    t('This looks like {kind}. The model keeps it in this chat.', { kind }),
  'C-ENV-3': (hhmm: string, reason: string) => t('Paused until {hhmm}: {reason}', { hhmm, reason }),
  'C-ENV-4': msg('Research only: your role cannot suggest orders.'),
  'C-STATE-not-configured': msg('Assistant not set up.'),
  'C-STATE-remote': msg('Chat data leaves this machine. An admin must accept this.'),

  // Status line
  'C-STAT-1': (n: number) =>
    t('Waiting for the model, {count} ahead', {
      count: plural(n, msg('{n} chat'), msg('{n} chats')),
    }),
  'C-STAT-2': msg('Loading the model'),
  'C-STAT-3': msg('Thinking'),
  'C-STAT-4': (n: number, max: number, label: string) =>
    t('Step {n} of up to {max}: {label}', { n, max, label }),
  'C-STAT-5': msg('Writing'),
  'C-STAT-6': msg('Still waiting for the first word'),
  'C-STAT-7': msg('Reconnecting. The answer continues on the server.'),
  'C-STAT-8': msg('Waiting for your answer. Answer any time to continue.'),
  'C-STAT-9': (n: number) => t('No new text for {n} s.', { n }),
  'C-STAT-10': (reason: string) => t('Waiting: {reason}. Starts when it clears.', { reason }),
  'C-STAT-11': msg('Thinking took too long. Answering without it.'),
  'C-STAT-12': msg('Not sent: offline for 5 minutes. Your message is back in the box.'),
  'C-STAT-not-sent-elsewhere': msg(
    'Not sent: a message in another chat. It is back in the message box there.',
  ),
  'C-STAT-sending': msg('Sending'),
  'C-STAT-start': msg('Starting the answer'),
  'C-STAT-loading': (estimateSeconds: number | null, slow: boolean) =>
    slow
      ? t('Starting the model. This load is slower than usual, the server is busy')
      : estimateSeconds
        ? t('Starting the model, usually about {n} s', { n: Math.round(estimateSeconds) })
        : t('Starting the model'),
  'C-STAT-warming': msg('Starting the model, almost ready'),
  'C-STAT-13': msg('Waiting for the model'),
  'C-STAT-14': msg('Stopping'),
  'C-STAT-15': msg('Finishing a change before it stops'),
  'C-STAT-2-model': (model: string) => t('Loading {model} into memory', { model }),

  // Live layer (status line, thinking, plan, ending summary)
  'C-LIVE-1': msg('Esc to stop'),
  'C-LIVE-2': (d: string, steps: number | null, tokens: string | null, rate: number | null) =>
    [
      t('Answered in {d}', { d }),
      steps ? plural(steps, msg('{n} step'), msg('{n} steps')) : null,
      tokens ? t('{n} tokens', { n: tokens }) : null,
      rate ? t('{rate} tok/s', { rate: Math.round(rate) }) : null,
    ]
      .filter(Boolean)
      .join(' · '),
  'C-LIVE-3': msg('Checking the server'),
  'C-LIVE-4': msg('Stopped · What should it do instead?'),
  'C-LIVE-5': (n: number) => t('Model offline · retrying in {n} s · Esc to cancel', { n }),
  'C-LIVE-6': (d: string, n: number, c: number) =>
    t('While you were away: answered in {d}, {steps}, {changes}.', {
      d,
      steps: plural(n, msg('{n} step'), msg('{n} steps')),
      changes: plural(c, msg('{n} change'), msg('{n} changes')),
    }),
  'C-LIVE-7': msg('(Answer ready)'),
  'C-LIVE-8': msg('(Needs your answer)'),
  'C-LIVE-tokens': (n: string, estimated: boolean) =>
    estimated ? t('~{n} tokens', { n }) : t('{n} tokens', { n }),
  'C-THINK-1': (d: string) => t('Thinking · {d}', { d }),
  'C-THINK-2': (d: string) => t('Thought for {d}', { d }),
  'C-THINK-3': (d: string) => t('Thinking stopped after {d}', { d }),
  'C-TOOL-23': msg('Running'),
  'C-TOOL-24-show': msg('Show details'),
  'C-TOOL-24-hide': msg('Hide details'),
  'C-TOOL-25': (label: string, n: number) => t('{label} {n} times', { label, n }),
  'C-TOOL-26': msg('Undone'),
  'C-PLAN-1': (done: number, total: number) => t('Plan · {done} of {total}', { done, total }),
  'C-PLAN-2': (n: number) => t('+{n} more', { n }),
  'C-PLAN-3': msg('skipped'),
  'C-PLAN-pending': msg('To do'),
  'C-PLAN-active': msg('Doing now'),
  'C-PLAN-done': msg('Done'),
  'C-A11Y-thinking': msg('Thinking'),
  'C-A11Y-plan': (n: number, total: number, text: string) =>
    t('Plan step {n} of {total}: {text}', { n, total, text }),

  // Endings and errors
  'C-END-1': msg('Cut off at the length limit.'),
  'C-END-2': msg('The model ran out of room before answering.'),
  'C-END-3': (n: number) =>
    t('Stopped after {count}.', { count: plural(n, msg('{n} tool step'), msg('{n} tool steps')) }),
  'C-END-4': msg('Stopped: the same step repeated three times. Here is what was found.'),
  'C-END-5': msg('Stopped: the model repeated itself.'),
  'C-END-6': msg('Stopped. Nothing changed.'),
  'C-END-6-changes': (n: number, summary: string) =>
    t('Stopped. {count}: {summary}.', {
      count: plural(n, msg('{n} change stands'), msg('{n} changes stand')),
      summary,
    }),
  'C-END-7': msg('Paused for an update, continues by itself'),
  'C-END-8': msg('Stopped: the time for this answer ran out.'),
  'C-ERR-1': msg('Cannot reach the model.'),
  'C-ERR-1-admin': msg('Check that Ollama is running.'),
  'C-ERR-2': msg('The model did not answer in 3 s.'),
  'C-ERR-3': msg('The model took over 90 s to load.'),
  'C-ERR-4': msg('The model stopped sending for 30 s. The text so far is kept.'),
  'C-ERR-5': msg('This answer took longer than 5 minutes and was stopped.'),
  'C-ERR-6': (n: number) =>
    t('The GPU is busy with another program. Trying again in {n} s.', { n }),
  'C-ERR-6-plain': msg('The GPU is busy with another program.'),
  'C-ERR-7': (x: string, y: string) => t('Model {x} is not installed, using {y}.', { x, y }),
  'C-ERR-8': msg('Interrupted when Stonks restarted.'),
  'C-ERR-9': msg('Sign in again. Your message is kept.'),
  'C-ERR-10': msg('Your session ended, so this answer and your queued messages were stopped.'),
  'C-ERR-11': msg('This model is not installed.'),
  'C-ERR-12': msg('The model ran out of GPU memory. Try a shorter chat or turn Thinking off.'),
  'C-ERR-13': (n: number) => t('The model is busy. Trying again in {n} s.', { n }),
  'C-ERR-14': msg('The model rejected the chat history. Retry starts from a clean copy.'),
  'C-ERR-15': msg('This chat cannot be changed from here: another device answered first.'),
  'C-MEM-2': msg('Earlier messages are summarized and no longer sent to the model.'),
  'C-MEM-2-plain': msg('Earlier messages are no longer sent to the model.'),
  'C-MEM-3': msg(
    "This message does not fit in the model's memory. Remove attachments or start a new chat.",
  ),
  'C-STALE-1': (date: string) => t('Figures in this chat are from {date}.', { date }),

  // Tool cards and grounding
  'C-TOOL-1': msg('Reads'),
  'C-TOOL-2': msg('Changes data'),
  'C-TOOL-4': (reason: string) => t('Failed: {reason}', { reason }),
  'C-TOOL-5': (n: number) => t('Timed out after {n} s', { n }),
  'C-TOOL-6': (reason: string) => t('Not run: {reason}', { reason }),
  'C-TOOL-7': msg('Data store busy, try again'),
  'C-TOOL-27': msg('Not run: the time for this answer ran out'),
  'C-TOOL-28': msg('Not run: the ticker has to be looked up first'),
  'C-TOOL-10': (n: number) =>
    t('{count} from the earlier version still stand.', {
      count: plural(n, msg('{n} change'), msg('{n} changes')),
    }),
  'C-TOOL-11': (thing: string, subject: string) =>
    subject ? t('No {thing} for {subject}.', { thing, subject }) : t('No {thing}.', { thing }),
  'C-TOOL-12': (n: number) =>
    t('Trimmed: the model saw the first {n} characters.', {
      n: n.toLocaleString(activeFormat().locale),
    }),
  'C-TOOL-13': (shown: number, n: number) =>
    t('Showing {shown} of {n}', { shown, n: n.toLocaleString(activeFormat().locale) }),
  'C-TOOL-14': msg('No longer exists'),
  'C-TOOL-15': msg('Changes in this turn'),
  'C-TOOL-16': msg('Done.'),
  'C-TOOL-17': msg('Open in Stonks'),
  'C-TOOL-18': msg('Show as table'),
  'C-TOOL-18-chart': msg('Show as chart'),
  'C-TOOL-19-adjusted': msg('Adjusted prices'),
  'C-TOOL-19-unadjusted': msg('Unadjusted prices'),
  'C-TOOL-20': msg('Some tool groups were turned off to keep the request small.'),
  'C-TOOL-21': msg('From an outside source'),
  'C-TOOL-22': msg('Not run: you moved on'),
  'C-TOOL-summary': (steps: number, seconds: string, changes: number) =>
    changes > 0
      ? t('{steps}, {seconds} s, {changes}', {
          steps: plural(steps, msg('{n} step'), msg('{n} steps')),
          seconds,
          changes: plural(changes, msg('{n} change'), msg('{n} changes')),
        })
      : t('{steps}, {seconds} s', {
          steps: plural(steps, msg('{n} step'), msg('{n} steps')),
          seconds,
        }),
  'C-GRND-1': msg('Checking figures'),
  'C-GRND-2': msg('Figures not checked. Each is marked Unverified.'),
  'C-GRND-3': (tool: string, key: string, time: string) =>
    t('Source: {tool}, {key}, as of {time}', { tool, key, time }),
  'C-GRND-4': msg('Unverified'),
  'C-GRND-4-name': msg('Unverified figure'),
  'C-GRND-5': (what: string, reason: string) =>
    t('Not checked: {what}, {reason}.', { what, reason }),
  'C-GRND-5-many': (items: string) => t('Not checked: {items}.', { items }),
  'C-GRND-5-item': (what: string, reason: string) => t('{what} ({reason})', { what, reason }),
  'C-GRND-6': (day: string, n: number) =>
    t('Prices as of {day} close, {count} old.', {
      day,
      count: plural(n, msg('{n} session'), msg('{n} sessions')),
    }),
  'C-GRND-7': msg('Most numbers here are not checked against Stonks data.'),
  'C-GRND-8': msg('Not done: no tool ran.'),
  'C-GRND-9': msg('Not from Stonks data.'),
  'C-GRND-10': (oldest: string, newest: string) =>
    t('Data from {oldest} to {newest}', { oldest, newest }),
  'C-GRND-11': msg('Not added up: PAPER and LIVE figures are kept apart.'),
  'C-GRND-12': (date: string) =>
    t("This test uses data after the model's training cutoff ({date}).", { date }),
  'C-GRND-13': (time: string, age: string) =>
    t('Broker data as of {time}, last sync {age}.', { time, age }),
  'C-GRND-14': msg('From model memory, not checked'),
  'C-GRND-15': (reason: string) => t('Data quality issue: {reason}', { reason }),
  'C-GRND-16': (date: string) => t('As known on {date}.', { date }),
  'C-GRND-17': msg('Compute it'),
  'C-GRND-18': (figure: string) =>
    t('Compute {figure} from Stonks data with the compute tool.', { figure }),
  'C-GRND-19': (date: string) =>
    t(
      "Part of this test is before the model's training cutoff ({date}). The model may remember those prices, so it is not clean evidence.",
      { date },
    ),
  'C-GRND-20': msg('See why'),
  'C-GRND-21': (time: string, age: string) =>
    t('Broker sync failed. Broker data as of {time}, last sync {age}.', { time, age }),
  'C-GRND-22': (what: string) => t('Source: your file {what}', { what }),
  'C-GRND-23': (what: string) => t('In the data this is {what}.', { what }),
  'C-GRND-24': (what: string) => t('In the data this is below zero: {what}.', { what }),
  'C-GRND-25': (what: string) => t('In the data this is above zero: {what}.', { what }),
  'C-GRND-26': msg('Show data'),
  'C-GRND-27': msg('It is close to a figure in the data, but the answer does not say which one.'),
  'C-GRND-28': (tool: string, key: string) => t('Source: {tool}, {key}, as of now', { tool, key }),
  'C-GRND-forecast': msg('Model forecast'),
  'C-GRND-backtest': msg('Backtest, not a promise'),

  // Confirming a change
  'C-CONF-1': (label: string) => `${label}?`,
  'C-CONF-3': (n: number, m: number | null) =>
    m === null
      ? t('Uses about {calls}.', {
          calls: plural(n, msg('{n} EODHD call'), msg('{n} EODHD calls')),
        })
      : t('Uses about {calls}. {left} left today.', {
          calls: plural(n, msg('{n} EODHD call'), msg('{n} EODHD calls')),
          left: m.toLocaleString(activeFormat().locale),
        }),
  'C-CONF-4': (n: number, duration: string) =>
    t(
      '{trials}, about {duration}. Runs on the same machine as the model, so answers will be slower.',
      { trials: plural(n, msg('{n} trial'), msg('{n} trials')), duration },
    ),
  'C-CONF-5': msg('Waiting for your confirm. Confirm any time to continue.'),
  'C-CONF-6': (n: number) =>
    t('The earlier answer made {count}. They stay.', {
      count: plural(n, msg('{n} change'), msg('{n} changes')),
    }),

  // Suggested order
  'C-ORD-head': msg('Suggested order'),
  'C-ORD-1': (stamp: string, side: string, qty: string, ticker: string) =>
    `${stamp} ${side} ${qty} ${ticker}`,
  'C-ORD-2-review': msg('Review in Approvals'),
  'C-ORD-2-discard': msg('Discard'),
  'C-ORD-3': (date: string, exchange: string, local: string, extended: boolean) =>
    t('Can first execute {date} {exchange} ({local}). {hours}.', {
      date,
      exchange,
      local,
      hours: extended ? t('Extended hours allowed') : t('Regular hours only'),
    }),
  'C-ORD-4': (hhmm: string) => t('Expired at {hhmm}.', { hhmm }),
  'C-ORD-4-button': msg('Re-check price'),
  'C-ORD-11': (n: number) =>
    n === 1
      ? t('Withdraw the suggested order and answer again?')
      : t('Withdraw {count} and answer again?', {
          count: plural(n, msg('{n} suggested order'), msg('{n} suggested orders')),
        }),
  'C-ORD-11-confirm': msg('Withdraw and answer again'),
  'C-ORD-11-keep': msg('Keep this version'),
  'C-ORD-12': (n: number) => t('Replaced by version {n}', { n }),
  'C-ORD-14': (reason: string) => t('Voided: {reason} since this was suggested.', { reason }),
  'C-ORD-15': msg("Waiting for today's trading run to finish."),
  'C-ORD-16': msg(
    'This order is approved and cannot be withdrawn. The new version will not suggest another.',
  ),
  'C-ORD-17': (hhmm: string) => t('Expires {hhmm}', { hhmm }),
  'C-ORD-20-halted': msg('Trading halted'),
  'C-ORD-20-unknown': msg('Halt status unknown'),
  'C-ORD-21': msg('Spreads are often wider near the open and close.'),
  'C-ORD-22': (when: string, hhmm: string) =>
    t('The submit window opens {when}. Expires {hhmm}.', { when, hhmm }),
  'C-OUT-1': msg('No changes. No orders.'),
  'C-OUT-2': (n: number, summary: string) =>
    t('{count}: {summary}. No orders.', {
      count: plural(n, msg('{n} change'), msg('{n} changes')),
      summary,
    }),
  'C-OUT-3': (n: number) =>
    t('{count} in Approvals. Nothing was sent to a broker.', {
      count: plural(n, msg('{n} suggested order waits'), msg('{n} suggested orders wait')),
    }),

  // Queue and edit
  'C-QUEUE-1': msg('Queued'),
  'C-QUEUE-2': msg('Esc moves queued messages back to the message box'),
  'C-QUEUE-3': msg('Waiting for your other chat.'),
  'C-QUEUE-4-card': msg('Held: answer the card above first.'),
  'C-QUEUE-4-stopped': msg('Held after you stopped the answer.'),
  'C-QUEUE-4-button': msg('Send now'),
  'C-QUEUE-5': msg('Starts after the edited answer.'),
  'C-QUEUE-6': msg('Only 10 queued messages per chat.'),
  'C-QUEUE-editing': msg('Waits while you edit it.'),
  'C-QUEUE-return-failed': msg('Queued messages could not be moved back. They are still queued.'),
  'C-QUEUE-bounced': (reason: string) =>
    t('Message not queued: {reason}. It is back in the message box.', {
      reason: reason.replace(/\.$/, ''),
    }),
  'C-QUEUE-started-while-editing': msg(
    'Your queued message started before the edit was saved. The edited text is in the message box.',
  ),
  'C-QUEUE-full': msg('Only 10 queued messages per chat. Wait for one to start.'),
  'C-STOP-stopping': msg('Stopping the answer'),
  'C-STOP-stopping-short': msg('Stopping'),
  'C-STOP-failed': msg('Could not stop the answer. Try again.'),
  'C-EDIT-not-sent': msg('Your edit was not sent. It is open again to try once more.'),
  'C-EDIT-1-send': msg('Send edit'),
  'C-EDIT-1-cancel': msg('Cancel'),
  'C-EDIT-2': (i: number, n: number) => t('Version {i} of {n}', { i, n }),
  'C-EDIT-3': msg('Wait for the answer or stop it to edit.'),
  'C-EDIT-5': msg('Back to editing'),

  // Return lines
  'C-BACK-1': (hhmm: string) => t('The answer finished at {hhmm}.', { hhmm }),
  'C-BACK-answer-failed': (hhmm: string) => t('An answer failed at {hhmm}.', { hhmm }),
  'C-BACK-draft-expired': (ticker: string, hhmm: string) =>
    t('The suggested order for {ticker} expired at {hhmm}.', { ticker, hhmm }),
  'C-BACK-draft-approved': (ticker: string, hhmm: string) =>
    t('The suggested order for {ticker} was approved at {hhmm}.', { ticker, hhmm }),
  'C-BACK-draft-rejected': (ticker: string, hhmm: string) =>
    t('The suggested order for {ticker} was rejected at {hhmm}.', { ticker, hhmm }),
  'C-BACK-lab-finished': (name: string, hhmm: string) =>
    t('The lab run of {name} finished at {hhmm}.', { name, hhmm }),
  'C-BACK-lab-failed': (name: string, hhmm: string) =>
    t('The lab run of {name} failed at {hhmm}.', { name, hhmm }),
  'C-BACK-halt-all': (hhmm: string) => t('Trading was paused for everyone at {hhmm}.', { hhmm }),
  'C-BACK-halt-you': (hhmm: string) => t('Trading was paused for you at {hhmm}.', { hhmm }),
  'C-BACK-halt-book': (name: string, hhmm: string) =>
    t('Trading was paused for {name} at {hhmm}.', { name, hhmm }),
  'C-BACK-6': msg('A change waits for your confirm.'),
  'C-BACK-7': (hhmm: string) => t('The assistant asked a question at {hhmm}.', { hhmm }),
  'C-BACK-8': (n: number) =>
    t('{count} sent.', {
      count: plural(n, msg('{n} queued message was'), msg('{n} queued messages were')),
    }),
  'C-BACK-answers': (n: number) =>
    t('{count} finished while you were away.', {
      count: plural(n, msg('{n} answer'), msg('{n} answers')),
    }),
  'C-BACK-orders': (n: number) =>
    t('{count} in Approvals.', {
      count: plural(n, msg('{n} suggested order waits'), msg('{n} suggested orders wait')),
    }),
  'C-BACK-failed': (n: number) =>
    t('{count} failed while you were away.', {
      count: plural(n, msg('{n} answer'), msg('{n} answers')),
    }),

  // Feedback
  'C-FB-1': msg('What was wrong? (optional)'),
  'C-OFF-READ': msg('Offline. This works again when the connection returns.'),
  'C-FB-1-share': msg('Share this chat for review'),

  // Announcements (status region, CHAT-A11Y-5)
  'C-A11Y-1': msg('Assistant is answering'),
  'C-A11Y-2': (label: string) => t('Tool failed: {label}', { label }),
  'C-A11Y-3': msg('Answer ready'),
  'C-A11Y-4': msg('Suggested order needs review'),
  'C-A11Y-5': msg('Copied'),
  'C-A11Y-6': msg('Queued messages moved back to the message box'),
  'C-A11Y-7': msg('Answer stopped'),
  'C-A11Y-8': (reason: string) => t('Answer failed: {reason}', { reason }),
  'C-A11Y-9': msg('Message queued'),
  'C-A11Y-10': msg('Waiting for your confirm'),
  'C-A11Y-11': msg('The assistant asked a question'),
  'C-A11Y-12': (i: number, n: number) => t('Version {i} of {n}', { i, n }),
  'C-A11Y-13': msg('Reconnecting'),
  'C-A11Y-14': msg('Reconnected'),
  'C-A11Y-15': msg('Message held until you are online'),
  'C-A11Y-16': msg('Message returned to the box'),
  'C-A11Y-17': msg('Editing your message'),
  'C-A11Y-18': msg('Edit cancelled'),
  'C-A11Y-19': msg('Copied'),
  'C-A11Y-20': msg('Queued message removed'),
} as const;

/**
 * The rows in the console language: a plain row is translated when it is
 * read, a builder translates its sentence when it is called.
 */
export const COPY: typeof EN = new Proxy(EN, {
  get(target, key, receiver) {
    const value: unknown = Reflect.get(target, key, receiver);
    return typeof value === 'string' ? t(value) : value;
  },
});

export type CopyId = keyof typeof COPY;
