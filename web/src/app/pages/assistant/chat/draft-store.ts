import { Injectable, inject } from '@angular/core';

import { SessionService } from '../../../core/auth/session.service';
import { jsonCodec, readStored, writeStored } from '../../../core/storage/stored';

export interface Draft {
  text: string;
  /** Uploaded attachment ids; chips come back through ATTACHMENTS_PORT.restore. */
  attachmentIds: string[];
}

export const DRAFT_DEBOUNCE_MS = 300;

const DRAFT = jsonCodec<Draft>((v) => {
  if (!v || typeof v !== 'object') return undefined;
  const d = v as Partial<Draft>;
  return {
    text: typeof d.text === 'string' ? d.text : '',
    attachmentIds: Array.isArray(d.attachmentIds)
      ? d.attachmentIds.filter((x) => typeof x === 'string')
      : [],
  };
});

/**
 * Unsent text and chips per chat (CHAT-CONV-4), in localStorage under
 * `stonks.assistant.draft.{userId}.{conversationKey}` (key `new` for an
 * unsaved chat). Saves are debounced 300 ms; storage errors never break typing.
 */
@Injectable({ providedIn: 'root' })
export class DraftStore {
  private readonly session = inject(SessionService, { optional: true });
  private readonly timers = new Map<string, ReturnType<typeof setTimeout>>();
  /** Drafts whose save still waits for its pause, by storage key. */
  private readonly unsaved = new Map<string, Draft>();

  private key(conversationKey: string): string {
    const user = this.session?.me()?.user_id ?? 'me';
    return `stonks.assistant.draft.${user}.${conversationKey}`;
  }

  /**
   * Where this tab keeps a person's messages that wait to be sent
   * (CHAT-CONV-24). Null until Stonks said who is there: a message must never
   * go out as somebody else's.
   */
  heldKey(): string | null {
    const user = this.session?.me()?.user_id;
    return user ? `stonks.assistant.held.${user}` : null;
  }

  load(conversationKey: string): Draft {
    const key = this.key(conversationKey);
    return this.unsaved.get(key) ?? readStored(key, DRAFT, { text: '', attachmentIds: [] });
  }

  save(conversationKey: string, draft: Draft): void {
    const key = this.key(conversationKey);
    const old = this.timers.get(key);
    if (old) clearTimeout(old);
    this.unsaved.set(key, draft);
    this.timers.set(
      key,
      setTimeout(() => {
        this.timers.delete(key);
        this.unsaved.delete(key);
        this.write(key, draft);
      }, DRAFT_DEBOUNCE_MS),
    );
  }

  /** Write now (leaving the chat, page hide). */
  saveNow(conversationKey: string, draft: Draft): void {
    const key = this.key(conversationKey);
    const old = this.timers.get(key);
    if (old) clearTimeout(old);
    this.timers.delete(key);
    this.unsaved.delete(key);
    this.write(key, draft);
  }

  clear(conversationKey: string): void {
    this.saveNow(conversationKey, { text: '', attachmentIds: [] });
  }

  /** A message of a chat that is not open was not sent: its text goes above the draft there. */
  giveBack(conversationKey: string, unsent: Draft): void {
    const d = this.load(conversationKey);
    this.saveNow(conversationKey, {
      text: [unsent.text, d.text].filter(Boolean).join('\n\n'),
      attachmentIds: [...new Set([...unsent.attachmentIds, ...d.attachmentIds])],
    });
  }

  /** A new chat got its id: carry the `new` draft over. */
  move(fromKey: string, toKey: string): void {
    const d = this.load(fromKey);
    this.clear(fromKey);
    if (d.text || d.attachmentIds.length) this.saveNow(toKey, d);
  }

  private write(key: string, draft: Draft): void {
    // Storage full or blocked: the draft lives on in memory for this view.
    writeStored(key, draft, DRAFT, 'local', {
      removeWhen: (d) => !d.text && !d.attachmentIds.length,
    });
  }
}
