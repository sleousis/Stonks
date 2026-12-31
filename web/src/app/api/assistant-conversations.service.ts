import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import type { ChatPage, ChatSummary, SearchHit } from '../pages/assistant/shell/models';
import { unwrap } from './api-call';
import {
  deleteAssistantConversation,
  exportAssistantConversation,
  getAssistantConversation,
  getAssistantConversationShare,
  getSharedAssistantChat,
  listAssistantConversations,
  purgeAssistantConversation,
  restoreAssistantConversation,
  searchAssistantMessages,
  shareAssistantConversation,
  summarizeAssistantConversation,
  unshareAssistantConversation,
  updateAssistantConversation,
} from './generated/sdk/assistant.gen';
import type {
  ChatShareView,
  ConversationUpdate,
  ConversationView,
  SharedChatView,
} from './generated/types.gen';

/** A chat's share link as its owner sees it. `path` is there only right after making it. */
export interface ChatShare extends ChatShareView {
  readonly path?: string;
}

export const PAGE_SIZE = 50;
/** Raw bytes for downloads: the client hands this to HttpRequest untouched. */
const AS_BLOB = { responseType: 'blob' } as object;

export function toSummary(v: ConversationView): ChatSummary {
  return {
    id: v.id,
    title: v.title,
    createdAt: v.createdAt,
    updatedAt: v.updatedAt,
    pinned: v.pinned ?? false,
    archived: v.archived ?? false,
    skillId: v.skill && !v.skill.deleted ? v.skill.id : null,
    skillName: v.skill && !v.skill.deleted ? v.skill.name : null,
    skillDeleted: !!v.skill?.deleted,
    portfolioId: v.portfolio?.id ?? null,
    portfolioName: v.portfolio?.name ?? null,
    portfolioLive: v.portfolio?.stamp === 'LIVE',
    portfolioGone: v.portfolio?.gone ?? false,
    running: v.running ?? false,
    pendingOrders: v.pendingOrders ?? 0,
    sharedCase: false,
    thinking: v.thinking ?? false,
    model: v.model ?? null,
    askBeforeChange: v.askBeforeChange ?? false,
    toolCategories: v.toolCategories ?? null,
    contextPct: v.contextPct ?? null,
    memoryOff: v.memoryOff ?? false,
    deletedAt: v.deleted ? (v.purgeAfter ?? v.updatedAt) : null,
    temporary: v.temporary ?? false,
  };
}

export interface ChatPatch {
  title?: string;
  pinned?: boolean;
  archived?: boolean;
  skillId?: string | null;
  portfolioId?: string | null;
  thinking?: boolean;
  askBeforeChange?: boolean;
  /** null: every category the role allows (the default). */
  toolCategories?: readonly string[] | null;
  /** Leave your saved memories out of this chat (CHAT-MEM-12). */
  memoryOff?: boolean;
}

/**
 * Your chats: list pages, search, rename, pin, archive, delete (soft, for 7
 * days), restore, export and summarize. Ownership is the server's job: any
 * other person's chat is a 404 (CHAT-PRIV-2).
 */
@Injectable({ providedIn: 'root' })
export class AssistantConversationsService {
  /** One page of chats (CHAT-LIST-10). Offset is the count already shown. */
  async page(
    offset: number,
    opts: { archived?: boolean; deleted?: boolean; q?: string } = {},
  ): Promise<ChatPage> {
    const page = await unwrap(
      listAssistantConversations({
        query: {
          limit: PAGE_SIZE,
          offset,
          archived: opts.archived,
          deleted: opts.deleted,
          q: opts.q || undefined,
        },
        headers: SILENT_HEADERS,
      }),
    );
    const items = page.items.map(toSummary);
    const seen = offset + items.length;
    return { items, nextCursor: seen < page.total && items.length > 0 ? String(seen) : null };
  }

  async get(id: string): Promise<ChatSummary> {
    return toSummary(
      await unwrap(
        getAssistantConversation({ path: { conversation_id: id }, query: { limit: 1 } }),
      ),
    );
  }

  async update(id: string, patch: ChatPatch): Promise<ChatSummary> {
    const body: ConversationUpdate = {};
    if (patch.title !== undefined) body.title = patch.title;
    if (patch.pinned !== undefined) body.pinned = patch.pinned;
    if (patch.archived !== undefined) body.archived = patch.archived;
    if (patch.skillId !== undefined) {
      if (patch.skillId === null) body.clearSkill = true;
      else body.skillId = patch.skillId;
    }
    if (patch.portfolioId !== undefined) {
      if (patch.portfolioId === null) body.clearPortfolio = true;
      else body.portfolioId = patch.portfolioId;
    }
    if (patch.thinking !== undefined) body.thinking = patch.thinking;
    if (patch.askBeforeChange !== undefined) body.askBeforeChange = patch.askBeforeChange;
    if (patch.memoryOff !== undefined) body.memoryOff = patch.memoryOff;
    if (patch.toolCategories !== undefined)
      body.toolCategories = patch.toolCategories === null ? null : [...patch.toolCategories];
    return toSummary(
      await unwrap(updateAssistantConversation({ path: { conversation_id: id }, body })),
    );
  }

  /** Soft delete; `discardOrders` withdraws pending suggested orders too (CHAT-GENUI-22). */
  async delete(id: string, discardOrders = false): Promise<void> {
    await unwrap(
      deleteAssistantConversation({
        path: { conversation_id: id },
        query: { discard_orders: discardOrders },
      }),
    );
  }

  async restore(id: string): Promise<ChatSummary> {
    return toSummary(await unwrap(restoreAssistantConversation({ path: { conversation_id: id } })));
  }

  /** Delete forever now: the hard purge of a chat in Recently deleted (CHAT-LIST-14). */
  async purge(id: string): Promise<void> {
    await unwrap(purgeAssistantConversation({ path: { conversation_id: id } }));
  }

  /** Message text search (CHAT-LIST-6); archived chats are included. */
  async search(q: string): Promise<readonly SearchHit[]> {
    const page = await unwrap(searchAssistantMessages({ query: { q } }));
    return page.items.map((h) => ({
      conversationId: h.conversationId,
      messageId: h.messageId,
      title: h.conversationTitle,
      snippet: h.snippet,
      matchStart: h.matchStart,
      matchEnd: h.matchEnd,
      query: h.snippet.slice(h.matchStart, h.matchEnd).trim() || q.trim(),
    }));
  }

  async summarize(id: string): Promise<void> {
    await unwrap(summarizeAssistantConversation({ path: { conversation_id: id } }));
  }

  /** The chat as Markdown, for a download (CHAT-PRIV-8). */
  async export(id: string, format: 'md' | 'json' = 'md'): Promise<Blob> {
    const data = await unwrap(
      exportAssistantConversation({ path: { conversation_id: id }, query: { format }, ...AS_BLOB }),
    );
    return data instanceof Blob
      ? data
      : new Blob([typeof data === 'string' ? data : JSON.stringify(data)]);
  }

  /**
   * A read-only link to the chat as it is now (CHAT-LIST-9). An earlier
   * link stops working. The path carries the token and is never shown again.
   */
  async share(id: string, showToolData: boolean): Promise<ChatShare> {
    const made = await unwrap(
      shareAssistantConversation({ path: { conversation_id: id }, body: { showToolData } }),
    );
    return {
      path: made.path,
      createdAt: made.createdAt,
      showToolData: made.showToolData,
      messages: made.messages,
    };
  }

  /** Whether the chat has a working link, without its token. */
  async shareState(id: string): Promise<ChatShare | null> {
    return (
      (await unwrap(
        getAssistantConversationShare({ path: { conversation_id: id }, headers: SILENT_HEADERS }),
      )) ?? null
    );
  }

  /** Stop sharing: the link stops working at once. */
  async unshare(id: string): Promise<void> {
    await unwrap(unshareAssistantConversation({ path: { conversation_id: id } }));
  }

  /** A chat someone shared, read only. */
  async shared(token: string): Promise<SharedChatView> {
    return unwrap(getSharedAssistantChat({ path: { token }, headers: SILENT_HEADERS }));
  }
}
