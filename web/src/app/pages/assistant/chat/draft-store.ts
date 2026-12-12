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

  private key(conversationKey: string): string {
    const user = this.session?.me()?.user_id ?? 'me';
    return `stonks.assistant.draft.${user}.${conversationKey}`;
  }

  load(conversationKey: string): Draft {
    return readStored(this.key(conversationKey), DRAFT, { text: '', attachmentIds: [] });
  }

  save(conversationKey: string, draft: Draft): void {
    const key = this.key(conversationKey);
    const old = this.timers.get(key);
    if (old) clearTimeout(old);
    this.timers.set(
      key,
      setTimeout(() => {
        this.timers.delete(key);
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
    this.write(key, draft);
  }

  clear(conversationKey: string): void {
    this.saveNow(conversationKey, { text: '', attachmentIds: [] });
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
