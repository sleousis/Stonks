import { DestroyRef, Injectable, InjectionToken, computed, inject, signal } from '@angular/core';

import {
  AssistantConversationsService,
  type ChatPatch,
} from '../../../api/assistant-conversations.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { errorMessage } from '../../../core/http/api-error';
import { ToastService } from '../../../core/notify/toast.service';
import { PrivateCachesService } from '../../../core/pwa/private-caches.service';
import { COPY } from './copy';
import type { ChatSummary, SearchHit } from './models';
import { t } from '../../../core/i18n/translate';

export type DeleteAnswer = 'discard' | 'keep' | 'cancel';

/** Other tabs of this browser hear about a delete or restore (CHAT-FAIL-30). */
export const CHAT_TABS = new InjectionToken<BroadcastChannel | null>('CHAT_TABS', {
  factory: () =>
    typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel('stonks.assistant.chats'),
});

/** Pause in typing before the server is asked for matching titles. */
export const TITLE_WAIT_MS = 250;

interface TabMessage {
  kind: 'deleted' | 'restored';
  id: string;
}

/** The old values of what `change` set, for each field that still shows it. */
function undoneWhereUnchanged(
  before: ChatSummary,
  now: ChatSummary,
  change: Partial<ChatSummary>,
): Partial<ChatSummary> {
  const keys = (Object.keys(change) as (keyof ChatSummary)[]).filter((k) => now[k] === change[k]);
  return Object.fromEntries(keys.map((k) => [k, before[k]]));
}

/** `rows` with `c` again, below the nearest row that stood above it in `before`. */
function putBack(
  rows: readonly ChatSummary[],
  c: ChatSummary,
  before: readonly ChatSummary[],
): ChatSummary[] {
  if (rows.some((r) => r.id === c.id)) return [...rows];
  const at = before.findIndex((r) => r.id === c.id);
  if (at < 0) return [...rows];
  const above = new Set(before.slice(0, at).map((r) => r.id));
  const place = rows.reduce((at, r, i) => (above.has(r.id) ? i + 1 : at), 0);
  return [...rows.slice(0, place), before[at], ...rows.slice(place)];
}

/**
 * The conversation list (spec 9.10): pages of 50, title filter on the
 * client over the loaded rows and those the server finds past them, message
 * search on the server, rename, pin, archive, delete with
 * Undo and Recently deleted. A failed page keeps the rows already shown
 * (CHAT-LIST-10); a failed change puts the row back as it was.
 */
@Injectable()
export class ChatListStore {
  private readonly api = inject(AssistantConversationsService);
  private readonly toasts = inject(ToastService);
  private readonly privateCaches = inject(PrivateCachesService);
  private readonly confirm = inject(ConfirmService);

  private readonly rows = signal<readonly ChatSummary[]>([]);
  readonly chats = this.rows.asReadonly();
  readonly state = signal<'idle' | 'loading' | 'ready' | 'error'>('idle');
  readonly error = signal<unknown>(null);
  readonly loadingMore = signal(false);
  private next: string | null = null;
  readonly hasMore = signal(false);

  readonly deleted = signal<readonly ChatSummary[]>([]);
  readonly deletedState = signal<'idle' | 'loading' | 'ready' | 'error'>('idle');
  /** The latest delete sent to the server. It never rejects. */
  private deleting: Promise<unknown> = Promise.resolve();

  readonly archivedRows = signal<readonly ChatSummary[]>([]);
  readonly archivedState = signal<'idle' | 'loading' | 'ready' | 'error'>('idle');
  /** The latest archive change sent to the server. It never rejects. */
  private archiving: Promise<unknown> = Promise.resolve();

  readonly hits = signal<readonly SearchHit[] | null>(null);
  readonly searching = signal(false);
  readonly searchError = signal<unknown>(null);
  /** Counts reads of the first page, so only the newest one's answer is shown. */
  private listRead = 0;
  /** Counts message searches, so only the newest one's answer is shown. */
  private textSearch = 0;

  /** The server is looking for the typed words in every title. */
  readonly findingTitles = signal(false);
  private titleQuery = '';
  private titleTimer: ReturnType<typeof setTimeout> | undefined;

  /** The C-DEL-1 question while it is open. */
  readonly askDelete = signal<{ chat: ChatSummary; answer: (a: DeleteAnswer) => void } | null>(
    null,
  );

  /** A chat another tab deleted; the page shows C-LIST-8 with Undo when it is open here. */
  readonly goneElsewhere = signal<string | null>(null);
  private readonly tabs = inject(CHAT_TABS);

  constructor() {
    const hear = (e: MessageEvent<TabMessage>) => {
      const m = e.data;
      if (m?.kind === 'deleted') {
        this.rows.update((rows) => rows.filter((r) => r.id !== m.id));
        this.goneElsewhere.set(m.id);
      } else if (m?.kind === 'restored' && this.goneElsewhere() === m.id) {
        this.goneElsewhere.set(null);
        void this.load();
      }
    };
    this.tabs?.addEventListener('message', hear);
    inject(DestroyRef, { optional: true })?.onDestroy(() => {
      clearTimeout(this.titleTimer);
      this.tabs?.removeEventListener('message', hear);
    });
  }

  private tell(kind: TabMessage['kind'], id: string): void {
    try {
      this.tabs?.postMessage({ kind, id } satisfies TabMessage);
    } catch {
      // A closed channel only loses the hint to other tabs.
    }
  }

  readonly count = computed(() => this.rows().filter((c) => !c.archived).length);

  /** First page again (and on refresh): marks and titles follow the server. */
  async load(): Promise<void> {
    const turn = ++this.listRead;
    this.state.set('loading');
    this.error.set(null);
    try {
      const page = await this.api.page(0);
      if (turn !== this.listRead) return;
      this.rows.set(page.items);
      this.next = page.nextCursor;
      this.hasMore.set(page.nextCursor !== null);
      this.state.set('ready');
      // The first page replaced the rows a running title search had found.
      if (this.titleQuery) this.findTitles(this.titleQuery);
    } catch (err) {
      if (turn !== this.listRead) return;
      this.error.set(err);
      this.state.set('error');
    }
  }

  async loadMore(): Promise<void> {
    if (!this.next || this.loadingMore()) return;
    this.loadingMore.set(true);
    const turn = this.listRead;
    try {
      const page = await this.api.page(Number(this.next));
      // The list was read anew meanwhile: this page followed the old one.
      if (turn !== this.listRead) return;
      const have = new Set(this.rows().map((c) => c.id));
      this.rows.update((rows) => [...rows, ...page.items.filter((c) => !have.has(c.id))]);
      this.next = page.nextCursor;
      this.hasMore.set(page.nextCursor !== null);
    } catch (err) {
      if (turn !== this.listRead) return;
      this.error.set(err);
      this.state.set('error');
    } finally {
      this.loadingMore.set(false);
    }
  }

  /** Put a chat the page learned about (created, branched, restored) at the top. */
  upsert(c: ChatSummary): void {
    this.rows.update((rows) => [c, ...rows.filter((r) => r.id !== c.id)]);
  }

  /** A change the server already made (a new title from the stream). */
  touch(id: string, change: Partial<ChatSummary>): void {
    this.rows.update((rows) => rows.map((c) => (c.id === id ? { ...c, ...change } : c)));
  }

  find(id: string | null): ChatSummary | null {
    return id ? (this.rows().find((c) => c.id === id) ?? null) : null;
  }

  async rename(id: string, title: string): Promise<boolean> {
    const clean = title.trim();
    if (!clean || clean.length > 80) return false;
    return this.patch(id, { title: clean });
  }

  setPinned(id: string, pinned: boolean): Promise<boolean> {
    return this.patch(id, { pinned });
  }

  async setArchived(id: string, archived: boolean): Promise<boolean> {
    const row = this.find(id) ?? this.archivedRows().find((c) => c.id === id) ?? null;
    if (!archived && row && !this.find(id)) this.upsert({ ...row, archived: false });
    const change = this.patch(id, { archived });
    this.archiving = Promise.all([this.archiving, change]);
    const ok = await change;
    if (ok) {
      this.archivedRows.update((list) =>
        archived && row
          ? [{ ...row, archived: true }, ...list.filter((c) => c.id !== id)]
          : list.filter((c) => c.id !== id),
      );
    }
    return ok;
  }

  /**
   * A change to one chat, shown at once. If the server refuses it, only what it
   * set is undone, and only where nothing newer came after it.
   */
  async patch(id: string, patch: ChatPatch): Promise<boolean> {
    const before = this.find(id);
    const change = patch as Partial<ChatSummary>;
    this.touch(id, change);
    try {
      const saved = await this.api.update(id, patch);
      this.rows.update((rows) => rows.map((c) => (c.id === id ? { ...c, ...saved } : c)));
      return true;
    } catch {
      const now = this.find(id);
      if (before && now) this.touch(id, undoneWhereUnchanged(before, now, change));
      return false;
    }
  }

  /**
   * Delete (CHAT-LIST-3): a chat with a suggested order waiting asks C-DEL-1
   * first (CHAT-GENUI-22). The row goes at once; an Undo toast stays 10 s and
   * holds while it has focus or the pointer.
   */
  async remove(c: ChatSummary): Promise<boolean> {
    let discard = false;
    if (c.pendingOrders > 0) {
      const answer = await new Promise<DeleteAnswer>((resolve) =>
        this.askDelete.set({ chat: c, answer: resolve }),
      );
      this.askDelete.set(null);
      if (answer === 'cancel') return false;
      discard = answer === 'discard';
    }
    const before = this.rows();
    this.rows.update((rows) => rows.filter((r) => r.id !== c.id));
    const sent = this.api.delete(c.id, discard);
    this.deleting = Promise.allSettled([this.deleting, sent]);
    try {
      await sent;
    } catch (err) {
      this.rows.update((rows) => putBack(rows, c, before));
      this.toasts.error(errorMessage(err), t('Could not delete the chat'));
      return false;
    }
    this.tell('deleted', c.id);
    this.deleted.update((list) => [c, ...list.filter((d) => d.id !== c.id)]);
    const text = c.sharedCase ? `${COPY['C-LIST-6']} ${COPY['C-DEL-2']}` : COPY['C-LIST-6'];
    this.toasts.success(text, undefined, { label: t('Undo'), run: () => this.restore(c.id) });
    return true;
  }

  answerDelete(answer: DeleteAnswer): void {
    this.askDelete()?.answer(answer);
  }

  async restore(id: string): Promise<ChatSummary | null> {
    try {
      const back = await this.api.restore(id);
      this.tell('restored', id);
      if (this.goneElsewhere() === id) this.goneElsewhere.set(null);
      this.deleted.update((list) => list.filter((c) => c.id !== id));
      this.upsert(back);
      return back;
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not restore the chat'));
      return null;
    }
  }

  /**
   * Delete forever now (CHAT-LIST-14): asks once, then the server purges the
   * chat at once instead of after 7 days. True when it is gone.
   */
  async purgeNow(c: ChatSummary): Promise<boolean> {
    const ok = await this.confirm.confirm({
      title: t('Delete "{title}" forever?', { title: c.title || t('Untitled chat') }),
      message: COPY['C-LIST-14-ASK'],
      confirmLabel: COPY['C-LIST-14'],
      tone: 'danger',
    });
    if (!ok) return false;
    try {
      await this.api.purge(c.id);
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not delete the chat forever'));
      return false;
    }
    this.deleted.update((list) => list.filter((d) => d.id !== c.id));
    // Gone here too: the browser may keep a copy for reading offline.
    void this.privateCaches.clear();
    return true;
  }

  /** Reads Recently deleted once every delete is saved, and again when one
   * was made during the read: an older answer would miss that chat. */
  async loadDeleted(): Promise<void> {
    this.deletedState.set('loading');
    try {
      let page: Awaited<ReturnType<AssistantConversationsService['page']>>;
      let seen: Promise<unknown>;
      do {
        seen = this.deleting;
        await seen;
        page = await this.api.page(0, { deleted: true });
      } while (seen !== this.deleting);
      this.deleted.set(page.items);
      this.deletedState.set('ready');
    } catch {
      this.deletedState.set('error');
    }
  }

  /** Reads the archive once every archive change is saved, and again when
   * one was made during the read: an older answer would lose that chat. */
  async loadArchived(): Promise<void> {
    this.archivedState.set('loading');
    try {
      let page: Awaited<ReturnType<AssistantConversationsService['page']>>;
      let seen: Promise<unknown>;
      do {
        seen = this.archiving;
        await seen;
        page = await this.api.page(0, { archived: true });
      } while (seen !== this.archiving);
      this.archivedRows.set(page.items.filter((c) => c.archived));
      this.archivedState.set('ready');
    } catch {
      this.archivedState.set('error');
    }
  }

  /**
   * Look for `q` in every title, not only the loaded pages: older chats and
   * archived ones (CHAT-LIST-7, CHAT-LIST-13). What the server finds joins
   * the rows, where the title filter shows it. A failed look-up leaves the
   * loaded rows to search.
   */
  findTitles(q: string): void {
    this.titleQuery = q.trim();
    clearTimeout(this.titleTimer);
    this.findingTitles.set(this.titleQuery !== '');
    if (!this.titleQuery) return;
    this.titleTimer = setTimeout(() => void this.fetchTitles(this.titleQuery), TITLE_WAIT_MS);
  }

  private async fetchTitles(q: string): Promise<void> {
    try {
      const pages = await Promise.all([
        this.api.page(0, { q }),
        this.api.page(0, { q, archived: true }),
      ]);
      if (q !== this.titleQuery) return;
      const have = new Set(this.rows().map((c) => c.id));
      const found = pages.flatMap((p) => p.items).filter((c) => !have.has(c.id));
      if (found.length) this.rows.update((rows) => [...rows, ...found]);
    } catch {
      // The loaded chats still match, and message search is still on offer.
    } finally {
      if (q === this.titleQuery) this.findingTitles.set(false);
    }
  }

  /** Search message text (CHAT-LIST-6), archived chats included (CHAT-LIST-7). */
  async searchMessages(q: string): Promise<void> {
    this.clearSearch();
    const query = q.trim();
    if (!query) return;
    const turn = this.textSearch;
    this.searching.set(true);
    try {
      const hits = await this.api.search(query);
      if (turn === this.textSearch) this.hits.set(hits);
    } catch (err) {
      if (turn === this.textSearch) this.searchError.set(err);
    } finally {
      if (turn === this.textSearch) this.searching.set(false);
    }
  }

  /** Drop the message search, an answer still on its way included. */
  clearSearch(): void {
    this.textSearch++;
    this.searching.set(false);
    this.hits.set(null);
    this.searchError.set(null);
  }
}
