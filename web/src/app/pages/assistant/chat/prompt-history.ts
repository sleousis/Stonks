import { Injectable, inject, signal } from '@angular/core';

import { AssistantKeysService } from '../../../api/assistant-keys.service';
import { SessionService } from '../../../core/auth/session.service';
import { fold } from '../../../core/i18n/fold';
import { jsonCodec, readStored, writeStored } from '../../../core/storage/stored';

/** One prompt you sent, newest first in every list. */
export interface PromptEntry {
  text: string;
  conversationId: string | null;
  title?: string | null;
  /** Epoch ms. */
  sentAt: number;
}

/** The ring kept per person in this browser (spec 5.7). */
export const HISTORY_MAX = 200;
/** Drafts cleared with Esc Esc, kept for this session (spec 5.7). */
export const CLEARED_MAX = 10;

/**
 * Newest first, consecutive duplicates merged (the newer one stays), at most
 * `max`. Entries from the server and this browser mix by time.
 */
export function mergeHistory(
  lists: readonly (readonly PromptEntry[])[],
  max = HISTORY_MAX,
): PromptEntry[] {
  const all = lists.flat().filter((e) => e.text.trim());
  all.sort((a, b) => b.sentAt - a.sentAt);
  const out: PromptEntry[] = [];
  for (const e of all) {
    const prev = out.at(-1);
    if (prev && prev.text.trim() === e.text.trim()) continue;
    out.push(e);
    if (out.length >= max) break;
  }
  return out;
}

/** The stored ring, merged and trimmed. A broken one reads as empty. */
const RING = jsonCodec<readonly PromptEntry[]>((v) =>
  Array.isArray(v) ? mergeHistory([v as PromptEntry[]]) : undefined,
);

/** Search what you asked: every word must appear, case and accents ignored. */
export function searchHistory(
  entries: readonly PromptEntry[],
  q: string,
  scope: 'chat' | 'all',
  conversationId: string | null,
): PromptEntry[] {
  const terms = fold(q).split(/\s+/).filter(Boolean);
  return entries.filter((e) => {
    if (scope === 'chat' && e.conversationId !== conversationId) return false;
    const text = fold(e.text);
    return terms.every((w) => text.includes(w));
  });
}

/**
 * Up and Down through history, as in a shell. Position -1 is the draft you
 * were typing; Down past the newest entry gives it back.
 */
export class HistoryWalker {
  private pos = -1;

  constructor(
    private readonly entries: readonly PromptEntry[],
    private readonly draft: string,
  ) {}

  get browsing(): boolean {
    return this.pos >= 0;
  }

  /** The next older prompt, or null at the oldest. */
  prev(): string | null {
    let p = this.pos + 1;
    // Skip an entry equal to what is shown, so Up never seems stuck.
    while (p < this.entries.length && this.entries[p].text === this.current()) p++;
    if (p >= this.entries.length) return null;
    this.pos = p;
    return this.entries[p].text;
  }

  /** The next newer prompt, or the draft once past the newest. */
  next(): string {
    if (this.pos <= 0) {
      this.pos = -1;
      return this.draft;
    }
    this.pos -= 1;
    return this.entries[this.pos].text;
  }

  private current(): string {
    return this.pos < 0 ? this.draft : this.entries[this.pos].text;
  }
}

/** A cleared or stashed draft: text, picked items and the mode it had. */
export interface SavedDraft {
  text: string;
  contextRefs: readonly { kind: string; id: string; label: string }[];
}

/**
 * Prompt history for the composer: a ring per person in localStorage, merged
 * with what the server stored (your own sent messages), plus the stack of
 * drafts cleared with Esc Esc this session.
 */
@Injectable({ providedIn: 'root' })
export class PromptHistory {
  private readonly api = inject(AssistantKeysService, { optional: true });
  private readonly session = inject(SessionService, { optional: true });

  readonly entries = signal<readonly PromptEntry[]>([]);
  private readonly cleared: SavedDraft[] = [];
  private loadedFor: string | null = null;
  private serverAt = 0;

  private key(): string {
    const me = this.session?.me?.() as { user_id?: string; id?: string } | null | undefined;
    return `stonks.assistant.history.${me?.user_id ?? me?.id ?? 'me'}`;
  }

  /** Read the ring for the signed-in person (once per person). */
  load(): readonly PromptEntry[] {
    const key = this.key();
    if (this.loadedFor === key) return this.entries();
    this.loadedFor = key;
    this.entries.set(readStored(key, RING, []));
    return this.entries();
  }

  /** A prompt you just sent. */
  record(text: string, conversationId: string | null, now = Date.now()): void {
    if (!text.trim()) return;
    this.load();
    this.entries.set(mergeHistory([[{ text, conversationId, sentAt: now }], this.entries()]));
    this.save();
  }

  /**
   * Merge what the server stored (sent from another device, or before this
   * browser kept a ring). At most once a minute; a server without the route
   * leaves the ring as it is.
   */
  async refresh(now = Date.now()): Promise<void> {
    this.load();
    if (!this.api || now - this.serverAt < 60_000) return;
    this.serverAt = now;
    try {
      const items = await this.api.promptHistory({ scope: 'all', limit: 100 });
      const server = items.map((i) => ({
        text: i.text,
        conversationId: i.conversationId,
        title: i.title ?? null,
        sentAt: typeof i.sentAt === 'number' ? i.sentAt : Date.parse(i.sentAt) || 0,
      }));
      this.entries.set(mergeHistory([this.entries(), server]));
      this.save();
    } catch {
      // The ring in this browser still works.
    }
  }

  pushCleared(d: SavedDraft): void {
    if (!d.text.trim() && !d.contextRefs.length) return;
    this.cleared.push(d);
    if (this.cleared.length > CLEARED_MAX) this.cleared.shift();
  }

  popCleared(): SavedDraft | null {
    return this.cleared.pop() ?? null;
  }

  hasCleared(): boolean {
    return this.cleared.length > 0;
  }

  private save(): void {
    // Storage full or blocked: the ring lives for this page only.
    writeStored(this.key(), this.entries(), RING);
  }
}
