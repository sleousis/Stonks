import type { ChatMessage } from './chat-state';
import { jsonCodec, readStored, writeStored } from '../../../core/storage/stored';

const SEEN_KEY = 'stonks.assistant.seen';
/** Chats remembered at most; the oldest are dropped. */
const MAX_CHATS = 200;
const SEEN = jsonCodec<Record<string, number>>((v) =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, number>) : undefined,
);

function newestRow(m: ChatMessage): number {
  return Math.max(m.id ?? 0, ...m.rowIds);
}

/** The newest answer that has finished (not streaming, stored). */
export function lastFinishedAnswer(messages: readonly ChatMessage[]): ChatMessage | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role === 'assistant' && !m.streaming && m.id !== null) return m;
  }
  return null;
}

/** Remember that you saw this chat's newest finished answer (CHAT-CONV-21). */
export function markSeen(chatId: string, messages: readonly ChatMessage[]): void {
  const last = lastFinishedAnswer(messages);
  if (!last) return;
  const all = readStored(SEEN_KEY, SEEN, {});
  const row = newestRow(last);
  if (all[chatId] === row) return;
  const rest = Object.entries(all).filter(([k]) => k !== chatId);
  const kept = Object.fromEntries(rest.slice(Math.max(0, rest.length - MAX_CHATS + 1)));
  // Storage blocked: nothing is remembered and every chat opens as before.
  writeStored(SEEN_KEY, { ...kept, [chatId]: row }, SEEN);
}

/**
 * The answer that finished after you last saw this chat, or null. A chat
 * never seen on this device has nothing unread, so it opens where it did.
 */
export function unreadAnswer(chatId: string, messages: readonly ChatMessage[]): ChatMessage | null {
  const seen = readStored(SEEN_KEY, SEEN, {})[chatId];
  if (typeof seen !== 'number') return null;
  const last = lastFinishedAnswer(messages);
  return last && newestRow(last) > seen ? last : null;
}
