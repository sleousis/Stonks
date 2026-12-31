import { Injectable, InjectionToken, type Signal, computed, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { filter, map } from 'rxjs';

import { AssistantBeside, type PageItem } from '../../../core/assistant/assistant-beside.service';

export interface OpenChat {
  /** Take the place of the current entry instead of adding one to the history. */
  replace?: boolean;
  /** A message to open at, and the search words to mark in it. */
  messageId?: number;
  query?: string;
}

/**
 * Where the chat lives: on its own page, with the open chat in the address, or
 * beside another page, whose address it must leave alone (CHAT-CONV-13). The
 * assistant page asks this for the open chat and never the router itself.
 */
export interface ChatPlace {
  /** Beside another page: one column, and keys only while the focus is inside. */
  readonly beside: boolean;
  readonly chatId: Signal<string | null>;
  readonly query: Signal<Record<string, unknown>>;
  /** What the page is about, offered to a new message as a removable reference. */
  readonly item: Signal<PageItem | null>;
  /** Show a chat, or a new one for null. */
  open(id: string | null, opts?: OpenChat): Promise<unknown>;
  /** The page's item is no longer wanted (a new chat, or the page closed). */
  dropItem(): void;
}

/** The assistant's own page: /assistant and /assistant/<id>. */
@Injectable({ providedIn: 'root' })
export class PageChatPlace implements ChatPlace {
  private readonly router = inject(Router);
  private readonly panel = inject(AssistantBeside);
  private readonly url = toSignal(
    this.router.events.pipe(
      filter((e) => e instanceof NavigationEnd),
      map(() => this.router.url),
    ),
    { initialValue: this.router.url },
  );
  private readonly tree = computed(() => this.router.parseUrl(this.url()));

  readonly beside = false;
  readonly chatId = computed(() => {
    const segs = this.tree().root.children['primary']?.segments ?? [];
    const at = segs.findIndex((s) => s.path === 'assistant');
    return at >= 0 ? (segs[at + 1]?.path ?? null) : null;
  });
  readonly query = computed(() => this.tree().queryParams as Record<string, unknown>);
  readonly item = this.panel.carried.asReadonly();

  open(id: string | null, opts: OpenChat = {}): Promise<unknown> {
    const queryParams = opts.messageId
      ? { m: opts.messageId, ...(opts.query ? { q: opts.query } : {}) }
      : undefined;
    return this.router.navigate(id ? ['/assistant', id] : ['/assistant'], {
      replaceUrl: opts.replace,
      queryParams,
    });
  }

  dropItem(): void {
    this.panel.carried.set(null);
  }
}

/** Beside another page: the open chat is kept by the panel, never in the address. */
@Injectable()
export class BesideChatPlace implements ChatPlace {
  private readonly panel = inject(AssistantBeside);
  /** A search hit belongs to the chat it opened. */
  private readonly hit = signal<OpenChat>({});

  readonly beside = true;
  readonly chatId = this.panel.chatId.asReadonly();
  readonly query = computed<Record<string, unknown>>(() => {
    const hit = this.hit();
    return hit.messageId ? { m: hit.messageId, q: hit.query } : {};
  });
  readonly item = this.panel.item;

  async open(id: string | null, opts: OpenChat = {}): Promise<void> {
    this.hit.set(opts);
    this.panel.chatId.set(id);
  }

  dropItem(): void {
    // The page is still there, so its item stays on offer.
  }
}

export const CHAT_PLACE = new InjectionToken<ChatPlace>('CHAT_PLACE', {
  providedIn: 'root',
  factory: () => inject(PageChatPlace),
});
