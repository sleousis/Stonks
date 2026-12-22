import type { SendBlock } from '../contracts';
import { COPY } from './copy';
import { t } from '../../../core/i18n/translate';
import { wordsLocale } from '../../../core/format/format';

export const MAX_CHARS = 8000;
export const COUNTER_FROM = Math.floor(MAX_CHARS * 0.8);

export interface SendContext {
  text: string;
  /** Chips ready to send with the message. */
  readyChips: number;
  /** Uploads or video reads still running. */
  pendingUploads: number;
  online: boolean;
  block: SendBlock | null;
  running: boolean;
  /** Another chat of yours is answering. */
  otherChatRunning: boolean;
  /** Server time now, for countdowns and reset times. */
  now: number;
  timeZone: string;
  locale: string;
  /** The chat's queue holds 10 messages (CHAT-QUEUE-1). */
  queueFull?: boolean;
}

export interface SendView {
  /** Send when idle; Queue with text while a turn runs; Stop when empty while a turn runs (CHAT-CONV-3). */
  mode: 'send' | 'queue' | 'stop';
  disabled: boolean;
  /** Why Send is disabled. Shown beside it and its accessible description (CHAT-CONV-22). */
  reason: string | null;
  /** A note beside an enabled Send (uploads, offline, another chat). */
  note: string | null;
  /** "6,500 of 8,000" from 80% of the limit (CHAT-CONV-6). */
  counter: string | null;
  over: boolean;
}

export function clock(ms: number, timeZone: string, locale = wordsLocale()): string {
  try {
    return new Intl.DateTimeFormat(locale, {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone,
    }).format(ms);
  } catch {
    return new Intl.DateTimeFormat('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      timeZone: 'UTC',
    }).format(ms);
  }
}

function blockReason(b: SendBlock, c: SendContext): string {
  const at = b.until ? clock(b.until, c.timeZone, c.locale) : '';
  switch (b.reason) {
    case 'model_offline':
      return COPY['C-SEND-5'](Math.max(1, Math.ceil(((b.until ?? c.now) - c.now) / 1000)));
    case 'rate_limited':
      return COPY['C-SEND-6'](at || t('a minute'));
    case 'daily_cap':
      return COPY['C-SEND-7'](at || t('midnight'));
    case 'frozen':
      return COPY['C-ENV-3'](at, b.text ?? t('too many changes in a row'));
    case 'not_configured':
      return COPY['C-STATE-not-configured'];
    case 'remote_model':
      return COPY['C-STATE-remote'];
  }
}

/**
 * What the Send button shows and why (CHAT-CONV-22). Send is disabled only
 * with a visible reason; Stop is never disabled. Uploads, offline and another
 * chat answering are notes beside an enabled Send: the message is held or
 * queued rather than refused (R1 M).
 */
export function sendView(c: SendContext): SendView {
  const length = c.text.length;
  const over = length > MAX_CHARS;
  const counter = length >= COUNTER_FROM ? COPY['C-SEND-12'](length) : null;
  const hasContent = c.text.trim().length > 0 || c.readyChips > 0 || c.pendingUploads > 0;
  const mode: SendView['mode'] = c.running ? (hasContent ? 'queue' : 'stop') : 'send';
  if (mode === 'stop') return { mode, disabled: false, reason: null, note: null, counter, over };

  // Offline, the status check fails too: that says nothing about the model,
  // so the message waits for the connection instead (CHAT-CONV-24, CHAT-PHONE-17).
  const block = !c.online && c.block?.reason === 'model_offline' ? null : c.block;
  let reason: string | null = null;
  if (block) reason = blockReason(block, c);
  else if (over) reason = COPY['C-SEND-3'];
  else if (mode === 'queue' && c.queueFull) reason = COPY['C-QUEUE-full'];
  else if (!hasContent) reason = COPY['C-SEND-1'];

  let note: string | null = null;
  if (!reason) {
    if (c.pendingUploads > 0) note = COPY['C-SEND-2'];
    else if (!c.online) note = COPY['C-SEND-4'];
    else if (c.otherChatRunning && !c.running) note = COPY['C-SEND-8'];
  }
  return { mode, disabled: reason !== null, reason, note, counter, over };
}
